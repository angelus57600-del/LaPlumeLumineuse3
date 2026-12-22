"""Faster inner loop for Qwen3-TTS, loaded by engine_worker.py inside the engine process.

For every 80 ms of sound the model predicts 15 small codes one after the other.
The library does it through the general ``generate()`` of transformers, whose
Python overhead leaves the graphics card mostly idle. The same calculation is
recorded once as a CUDA graph and replayed (measured: 197 ms -> 27 ms per step).
"""
from __future__ import annotations

from types import SimpleNamespace

import torch
import torch.nn.functional as F

# One graph only: each one keeps its own graphics memory, and the card is often shared with other
# programs. Smaller groups are padded, which costs almost nothing.
GRAPH_ROWS = 8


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


def install(talker, should_stop=lambda: False) -> FastPredictor:
    """Speed up a loaded talker model."""
    fast = FastPredictor(talker.code_predictor, should_stop)
    talker.code_predictor.generate = fast.generate
    return fast
