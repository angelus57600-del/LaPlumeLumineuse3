; La Plume Lumineuse 3 — installateur Inno Setup 6
; Construit par build\compile.bat (ne pas compiler seul : build\python et build\dist doivent exister).

#define AppName "La Plume Lumineuse"
#define AppVersion "3.2.3"
#define AppExe "La Plume Lumineuse.exe"
#define Root ".."

[Setup]
AppId={{8C37588C-776A-46C5-ACB9-E74EA0A0BF77}
AppName={#AppName} 3
AppVersion={#AppVersion}
AppPublisher=Angelus Lu
AppCopyright=Copyright (c) 2026 Angelus Lu - Tous droits reserves
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\La Plume Lumineuse 3
DefaultGroupName=La Plume Lumineuse 3
DisableDirPage=no
UsePreviousAppDir=yes
; Installation dans le profil (pas de droits administrateur) : le Python
; integre reste modifiable pour installer la voix clonee a la demande.
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} 3
OutputDir=Output
OutputBaseFilename=LaPlumeLumineuse3_Installateur
SetupIconFile={#Root}\assets\icon.ico
WizardImageFile=logo_installer.bmp
WizardSmallImageFile=logo_small.bmp
WizardImageStretch=yes
WizardStyle=modern
LicenseFile=LICENCE.txt
Compression=lzma2/ultra64
SolidCompression=yes
DisableProgramGroupPage=auto
CloseApplications=yes
CloseApplicationsFilter=*.exe
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[CustomMessages]
french.WelcomeLabel2=La Plume Lumineuse lit vos livres a voix haute avec des voix naturelles.%n%nVos reglages et votre bibliotheque sont conserves dans votre profil.%n%nCliquez sur Suivant pour continuer.

[Tasks]
Name: "desktopicon"; Description: "Creer un raccourci sur le Bureau"; GroupDescription: "Options :"

[Files]
Source: "{#Root}\build\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Root}\main.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Root}\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Root}\LICENSES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENCE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Root}\laplume\*"; DestDir: "{app}\laplume"; Excludes: "__pycache__,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\assets\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\voices\*"; DestDir: "{app}\voices"; Excludes: "huggingface_cache,piper_downloaded,recorded,designs"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\build\python\*"; DestDir: "{app}\python"; Excludes: "__pycache__,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\Desinstaller {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Lancer {#AppName} maintenant"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Le programme seulement : les donnees utilisateur (%APPDATA%\LaPlumeLumineuse) sont conservees.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\laplume"
