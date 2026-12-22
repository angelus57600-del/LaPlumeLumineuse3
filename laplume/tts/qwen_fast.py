"""Faster inner loop for Qwen3-TTS, loaded by engine_worker.py inside the engine process.

For every 80 ms of sound the model predicts 15 small codes one after the other.
The library does it through the general ``generate()`` of transformers, whose
Python overhead leaves the graphics card mostly idle. The same calculation is
recorded once as a CUDA graph and replayed (measured: 197 ms -> 27 ms per step).
``FastTalker`` does the same with the complete step.
"""
from __future__ import annotations

from types import SimpleNamespace

import torch
import torch.nn.functional as F

# One graph only: each one keeps its own graphics memory, and the card is often shared with other
# programs. Smaller groups are padded, which costs almost nothing.
GRAPH_ROWS = 8
CAPACITY = 640            # longest prompt + speech, in steps of 80 ms (about 50 s)
CHECK_EVERY = 4           # asking the card whether every passage is finished makes it wait


class Cancelled(RuntimeError):
    """The program no longer wants this recording."""


def _rotate(x):
    half = x.shape[-1] // 2
    return torch.cat((-x[..., half:], x[..., :half]), -1)


class FastPredictor:
    """Drop-in replacement of ``code_predictor.generate``."""

    def __init__(self, predictor, should_stop=lambda: False) -> None:
        self.predictor, self.model = predictor, predictor.model
        self.original = predictor.generate
        self.should_stop = should_stop
        self.count = predictor.config.num_code_groups - 1
        self.graphs: dict[tuple, tuple] = {}
        self.usable = True
        weight = predictor.lm_head[0].weight
        self.device = weight.device
        positions = torch.arange(self.count + 1, device=self.device)[None]
        cos, sin = self.model.rotary_emb(torch.zeros(1, 1, 1, device=self.device, dtype=weight.dtype), positions)
        self.cos, self.sin = cos[:, None], sin[:, None]
        self.mask = torch.ones(2, 2, dtype=torch.bool, device=self.device).tril()

    def _layers(self, x, start: int, cache: list):
        cos, sin = (t[:, :, start:start + x.shape[1]] for t in (self.cos, self.sin))
        for i, layer in enumerate(self.model.layers):
            attn = layer.self_attn
            h = layer.input_layernorm(x)
            shape = (*h.shape[:2], -1, attn.head_dim)
            q = attn.q_norm(attn.q_proj(h).view(shape)).transpose(1, 2)
            k = attn.k_norm(attn.k_proj(h).view(shape)).transpose(1, 2)
            v = attn.v_proj(h).view(shape).transpose(1, 2)
            q, k = q * cos + _rotate(q) * sin, k * cos + _rotate(k) * sin
            if cache[i] is not None:
                k, v = torch.cat((cache[i][0], k), 2), torch.cat((cache[i][1], v), 2)
            cache[i] = (k, v)
            if attn.num_key_value_groups > 1:
                k = k.repeat_interleave(attn.num_key_value_groups, 1)
                v = v.repeat_interleave(attn.num_key_value_groups, 1)
            out = F.scaled_dot_product_attention(q, k, v, attn_mask=self.mask if start == 0 else None,
                                                 scale=attn.scaling)
            x = x + attn.o_proj(out.transpose(1, 2).reshape(*h.shape[:2], -1))
            x = x + layer.mlp(layer.post_attention_layernorm(x))
        return self.model.norm(x)[:, -1]

    def codes(self, embeds, noise=None, temperature: float = 1.0, top_k: int = 0):
        """The 15 codes; random draw when *noise* (Gumbel) is given, most likely ones otherwise."""
        cache = [None] * len(self.model.layers)
        x, start, codes = self.predictor.small_to_mtp_projection(embeds), 0, []
        for i in range(self.count):
            logits = self.predictor.lm_head[i](self._layers(x, start, cache)).float()
            start += x.shape[1]
            if noise is not None:
                logits = logits / temperature
                logits = logits.masked_fill(logits < logits.topk(top_k).values[:, -1:], float("-inf")) + noise[:, i]
            code = logits.argmax(-1, keepdim=True)
            codes.append(code)
            if i + 1 < self.count:
                x = self.predictor.small_to_mtp_projection(self.model.codec_embedding[i](code))
        return torch.cat(codes, 1)

    def _replay(self, embeds, temperature: float, top_k: int):
        rows = embeds.shape[0]
        size = max(rows, GRAPH_ROWS)
        if size != rows:
            embeds = torch.cat((embeds, embeds[:1].expand(size - rows, -1, -1)))
        # The draw stays outside the graph, which would otherwise repeat it.
        noise = -torch.empty(size, self.count, self.predictor.config.vocab_size,
                             device=self.device).exponential_().log()
        key = (size, temperature, top_k)
        if key not in self.graphs:
            inputs, draw = embeds.clone(), noise.clone()
            for _ in range(2):
                self.codes(inputs, draw, temperature, top_k)
            torch.cuda.synchronize()
            graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(graph):
                out = self.codes(inputs, draw, temperature, top_k)
            self.graphs[key] = (graph, inputs, draw, out)
        graph, inputs, draw, out = self.graphs[key]
        inputs.copy_(embeds)
        draw.copy_(noise)
        graph.replay()
        return out[:rows].clone()

    def generate(self, inputs_embeds, do_sample=True, temperature=0.9, top_k=50, top_p=1.0, **kwargs):
        """Same arguments as the library; anything unusual goes back to it."""
        if self.should_stop():
            raise Cancelled("enregistrement abandonné")
        if self.usable and do_sample and top_k and top_p in (None, 1.0):
            try:
                return SimpleNamespace(sequences=self._replay(inputs_embeds, float(temperature), int(top_k)))
            except torch.cuda.OutOfMemoryError:
                raise                                   # the program retries with a smaller group
            except Exception as exc:
                self.usable = False
                self.graphs.clear()
                print(f"Boucle rapide indisponible, méthode d'origine : {exc}", flush=True)
        return self.original(inputs_embeds=inputs_embeds, do_sample=do_sample, temperature=temperature,
                             top_k=top_k, top_p=top_p, **kwargs)


class FastTalker:
    """Drop-in replacement of ``talker.generate``: the whole step runs in one CUDA graph.

    A step reads the previous sound code, predicts its 15 companions, runs the 28 layers
    of the main model and draws the next code, without returning to Python. Everything it
    needs lives in fixed tensors, since a graph always works at the same addresses.
    """

    def __init__(self, talker, predictor: FastPredictor, should_stop=lambda: False) -> None:
        self.talker, self.model, self.predictor = talker, talker.model, predictor
        self.original = talker.generate
        self.should_stop = should_stop
        self.usable = True
        self.graph = self.settings = None

    def _allocate(self, settings: tuple) -> None:
        eos, suppressed = settings[0], settings[1]
        config, device = self.talker.config, self.predictor.device
        dtype = self.talker.codec_head.weight.dtype
        rows, width, vocab = GRAPH_ROWS, config.hidden_size, config.vocab_size
        attn = self.model.layers[0].self_attn
        shape = (rows, config.num_key_value_heads, CAPACITY, attn.head_dim)
        self.keys = [torch.zeros(shape, device=device, dtype=dtype) for _ in self.model.layers]
        self.values = [torch.zeros(shape, device=device, dtype=dtype) for _ in self.model.layers]
        positions = torch.arange(CAPACITY, device=device)[None, None].expand(3, 1, -1)
        cos, sin = self.model.rotary_emb(torch.zeros(1, 1, 1, device=device, dtype=dtype), positions)
        self.cos, self.sin = cos[0, 0].clone(), sin[0, 0].clone()      # the three axes are equal for speech
        self.token = torch.zeros(rows, 1, dtype=torch.long, device=device)
        self.hidden = torch.zeros(rows, 1, width, dtype=dtype, device=device)
        self.text = torch.zeros(rows, CAPACITY, width, dtype=dtype, device=device)
        self.visible = torch.zeros(rows, CAPACITY, dtype=torch.bool, device=device)
        self.shift = torch.zeros(rows, dtype=torch.long, device=device)
        self.place = torch.zeros(1, dtype=torch.long, device=device)
        self.count = torch.zeros(1, dtype=torch.long, device=device)
        self.seen = torch.zeros(rows, vocab, dtype=torch.bool, device=device)
        self.finished = torch.zeros(rows, 1, dtype=torch.bool, device=device)
        self.codes = torch.zeros(rows, CAPACITY, config.num_code_groups, dtype=torch.long, device=device)
        self.draw = torch.zeros(rows, vocab, device=device)
        self.sub_draw = torch.zeros(rows, self.predictor.count, self.predictor.predictor.config.vocab_size,
                                    device=device)
        self.banned = torch.zeros(vocab, dtype=torch.bool, device=device)
        self.banned[list(suppressed)] = True
        self.is_eos = torch.zeros(vocab, dtype=torch.bool, device=device)
        self.is_eos[eos] = True

    def _pick(self, logits, too_short):
        """Next code of each row, with the same rules as the library."""
        eos, _banned, penalty, temperature, top_k = self.settings[:5]
        logits = logits.float()
        logits = torch.where(self.seen, torch.where(logits < 0, logits * penalty, logits / penalty), logits)
        logits = logits.masked_fill(self.banned | (self.is_eos & too_short), float("-inf")) / temperature
        logits = logits.masked_fill(logits < logits.topk(top_k).values[:, -1:], float("-inf"))
        code = (logits + self.draw).argmax(-1, keepdim=True)
        code = code.masked_fill(self.finished, eos)
        self.token.copy_(code)
        self.finished.logical_or_(code == eos)
        self.seen.scatter_(1, code, True)

    def _step(self) -> None:
        sub_temperature, sub_top_k = self.settings[5:7]
        embed = self.model.codec_embedding(self.token)
        codes = self.predictor.codes(torch.cat((self.hidden, embed), 1), self.sub_draw, sub_temperature, sub_top_k)
        self.codes.index_copy_(1, self.count, torch.cat((self.token, codes), 1)[:, None])
        tables = self.predictor.model.codec_embedding
        x = torch.cat([embed] + [tables[i](codes[:, i:i + 1]) for i in range(codes.shape[1])], 1).sum(1, keepdim=True)
        x = x + self.text.index_select(1, self.count)
        self.visible.index_fill_(1, self.place, True)
        mask = self.visible[:, None, None]
        where = self.place + self.shift
        cos, sin = self.cos[where][:, None, None], self.sin[where][:, None, None]
        rows = x.shape[0]
        for i, layer in enumerate(self.model.layers):
            attn = layer.self_attn
            h = layer.input_layernorm(x)
            shape = (rows, 1, -1, attn.head_dim)
            q = attn.q_norm(attn.q_proj(h).view(shape)).transpose(1, 2)
            k = attn.k_norm(attn.k_proj(h).view(shape)).transpose(1, 2)
            v = attn.v_proj(h).view(shape).transpose(1, 2)
            q, k = q * cos + _rotate(q) * sin, k * cos + _rotate(k) * sin
            self.keys[i].index_copy_(2, self.place, k)
            self.values[i].index_copy_(2, self.place, v)
            # Heads sharing the same keys are asked together instead of copying those keys.
            q = q.reshape(rows, k.shape[1], attn.num_key_value_groups, attn.head_dim)
            out = F.scaled_dot_product_attention(q, self.keys[i], self.values[i], attn_mask=mask, scale=attn.scaling)
            x = x + attn.o_proj(out.reshape(rows, 1, -1))
            x = x + layer.mlp(layer.post_attention_layernorm(x))
        x = self.model.norm(x)
        self.hidden.copy_(x)
        self._pick(self.talker.codec_head(x)[:, -1], self.count < self.settings[7] - 1)
        self.place.add_(1)
        self.count.add_(1)

    def _draw(self, random: bool) -> None:
        # Outside the graph, which would otherwise repeat the same draw. Without it: most likely codes.
        for noise in (self.draw, self.sub_draw):
            if random:
                noise.exponential_().log_().neg_()
            else:
                noise.zero_()

    def _record(self, settings: tuple) -> None:
        self.graph, self.settings = None, settings
        self._allocate(settings)
        for _ in range(2):
            self._step()
        torch.cuda.synchronize()
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph):
            self._step()
        self.graph = graph

    def _load(self, embeds, mask, text, pad, random: bool) -> None:
        """Read the prompt with the library, then copy its state into the fixed tensors."""
        rows, length = embeds.shape[:2]
        start = self.talker(inputs_embeds=embeds, attention_mask=mask, use_cache=True, output_hidden_states=False,
                            trailing_text_hidden=text, tts_pad_embed=pad,
                            cache_position=torch.arange(length, device=embeds.device))
        for i, layer in enumerate(start.past_key_values.layers):
            self.keys[i][:rows, :, :length].copy_(layer.keys)
            self.values[i][:rows, :, :length].copy_(layer.values)
        self.hidden.zero_()
        self.hidden[:rows].copy_(start.past_hidden)
        self.text.copy_(pad.reshape(1, 1, -1).expand_as(self.text))
        self.text[:rows, :text.shape[1]].copy_(text)
        self.visible.fill_(False)
        self.visible[:, 0] = True                       # unused rows: something to look at
        self.visible[:rows, :length].copy_(mask.bool())
        self.shift.zero_()
        self.shift[:rows].copy_(mask.sum(1) - length)
        self.place.fill_(length)
        self.count.zero_()
        self.seen.fill_(False)
        self.finished.fill_(True)
        self.finished[:rows] = False
        self._draw(random)
        logits = torch.zeros(GRAPH_ROWS, start.logits.shape[-1], device=embeds.device)
        logits[:rows].copy_(start.logits[:, -1])
        self._pick(logits, torch.ones_like(self.count, dtype=torch.bool))

    def _run(self, embeds, mask, text, pad, steps: int, settings: tuple, random: bool):
        if self.graph is None or self.settings != settings:
            self._record(settings)
        self._load(embeds, mask, text, pad, random)
        done = 0
        while done < steps:
            if done % CHECK_EVERY == 0:
                if self.should_stop():
                    raise Cancelled("enregistrement abandonné")
                if bool(self.finished.all()):
                    break
            self._draw(random)
            self.graph.replay()
            done += 1
        rows = embeds.shape[0]
        codes = self.codes[:rows, :done].clone()
        unused = torch.zeros(rows, 1, 1, device=codes.device)
        # The library expects one entry for the prompt, then one per step.
        return SimpleNamespace(hidden_states=[((unused,), None)] + [((unused,), codes[:, i]) for i in range(done)])

    def generate(self, inputs_embeds, attention_mask, trailing_text_hidden, tts_pad_embed, **options):
        """Same arguments as the library; anything unusual goes back to it."""
        steps = int(options.get("max_new_tokens", 0)) - 1
        random = bool(options.get("do_sample"))
        fits = (inputs_embeds.shape[0] <= GRAPH_ROWS and steps > 0
                and max(inputs_embeds.shape[1], trailing_text_hidden.shape[1]) + steps + CHECK_EVERY <= CAPACITY
                and options.get("top_p") in (None, 1.0) and options.get("subtalker_top_p") in (None, 1.0)
                and options.get("top_k") and options.get("subtalker_top_k")
                and random == bool(options.get("subtalker_dosample"))
                and isinstance(options.get("eos_token_id"), int))
        if self.usable and fits:
            settings = (options["eos_token_id"], tuple(options.get("suppress_tokens") or ()),
                        float(options.get("repetition_penalty") or 1.0), float(options.get("temperature") or 1.0),
                        int(options["top_k"]), float(options.get("subtalker_temperature") or 1.0),
                        int(options["subtalker_top_k"]), int(options.get("min_new_tokens") or 0))
            try:
                return self._run(inputs_embeds, attention_mask, trailing_text_hidden, tts_pad_embed,
                                 steps, settings, random)
            except (Cancelled, torch.cuda.OutOfMemoryError):
                raise
            except Exception as exc:
                self.usable = False
                self.graph = None
                self.keys = self.values = []
                print(f"Boucle complète indisponible, méthode précédente : {exc}", flush=True)
        return self.original(inputs_embeds=inputs_embeds, attention_mask=attention_mask,
                             trailing_text_hidden=trailing_text_hidden, tts_pad_embed=tts_pad_embed, **options)


def decode_in_pairs(tokenizer) -> None:
    """Codes to sound, two passages at a time: as fast as eight, with 1.2 GB of memory instead of 4.8."""
    original = tokenizer.decode

    def decode(encoded, *args, **kwargs):
        if not isinstance(encoded, list) or len(encoded) <= 2:
            clips, rate = original(encoded, *args, **kwargs)
        else:
            clips = []
            for i in range(0, len(encoded), 2):
                some, rate = original(encoded[i:i + 2], *args, **kwargs)
                clips.extend(some)
        torch.cuda.empty_cache()              # the card is often shared with other programs
        return clips, rate

    tokenizer.decode = decode


def install(talker, should_stop=lambda: False) -> FastTalker:
    """Speed up a loaded talker model."""
    predictor = FastPredictor(talker.code_predictor, should_stop)
    talker.code_predictor.generate = predictor.generate       # used when the complete loop cannot be
    fast = FastTalker(talker, predictor, should_stop)
    talker.generate = fast.generate
    return fast
