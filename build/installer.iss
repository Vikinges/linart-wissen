; LinArt Wissen - Inno Setup script (offline installer: program + search model, nothing is downloaded later)
#ifndef AppVersion
  #define AppVersion "1.2.2"
#endif
#define AppName "LinArt Wissen"
#define AppExe "LinArtWissen.exe"
#define Repo "https://github.com/Vikinges/linart-wissen"

[Setup]
AppId={{B7D0C3A4-52E1-4F6C-8A37-3E9B6D41C5F2}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=LinArt Labs
AppPublisherURL=https://linart.club
AppSupportURL={#Repo}/issues
AppCopyright=© 2026 LinArt Labs
VersionInfoCompany=LinArt Labs
VersionInfoDescription=LinArt Wissen Setup
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
DisableDirPage=yes
DisableReadyPage=yes
OutputDir=output
OutputBaseFilename=LinArtWissen-Setup-{#AppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
WizardStyle=modern dark
WizardImageFile=assets\wizard_large.bmp
WizardSmallImageFile=assets\wizard_small.bmp
WizardImageStretch=yes
Compression=lzma2/fast
SolidCompression=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; per-user install: no administrator prompt
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
ShowLanguageDialog=no
LanguageDetectionMethod=uilanguage
CloseApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
en.Welcome=Ask your own documents and get an answer with a link to the page. Everything stays on this PC.%n%nNeeds Windows 10/11 64-bit and about 1.5 GB of disk space. The search model is included.%n%nThe answers are written by a language model in LM Studio (free, lmstudio.ai).
de.Welcome=Fragen Sie Ihre eigenen Dokumente und erhalten Sie eine Antwort mit Seitenangabe. Alles bleibt auf diesem PC.%n%nBenötigt Windows 10/11 64-Bit und etwa 1,5 GB Speicherplatz. Das Suchmodell ist enthalten.%n%nDie Antworten schreibt ein Sprachmodell in LM Studio (kostenlos, lmstudio.ai).
ru.Welcome=Задавайте вопросы своим документам и получайте ответ со ссылкой на страницу. Всё остаётся на этом компьютере.%n%nНужны Windows 10/11 64-бит и около 1,5 ГБ места. Модель для поиска уже внутри.%n%nОтветы пишет языковая модель в LM Studio (бесплатно, lmstudio.ai).
en.FolderTitle=Your documents
de.FolderTitle=Ihre Dokumente
ru.FolderTitle=Ваши документы
en.FolderSub=Which folder should LinArt Wissen read?
de.FolderSub=Welchen Ordner soll LinArt Wissen lesen?
ru.FolderSub=Какую папку читать программе?
en.FolderText=PDF, DOCX, TXT, MD, HTML and CSV files in this folder and its subfolders become searchable. The files are only read, never changed. You can add more folders later in the program.
de.FolderText=PDF-, DOCX-, TXT-, MD-, HTML- und CSV-Dateien in diesem Ordner und seinen Unterordnern werden durchsuchbar. Die Dateien werden nur gelesen, nie verändert. Weitere Ordner können Sie später im Programm hinzufügen.
ru.FolderText=Программа будет искать по файлам PDF, DOCX, TXT, MD, HTML и CSV в этой папке и во вложенных. Файлы только читаются и не меняются. Другие папки можно добавить позже в программе.
en.Launch=Start LinArt Wissen
de.Launch=LinArt Wissen starten
ru.Launch=Запустить LinArt Wissen
en.GetLM=LM Studio was not found: open the download page (lmstudio.ai)
de.GetLM=LM Studio wurde nicht gefunden: Download-Seite öffnen (lmstudio.ai)
ru.GetLM=LM Studio не найден: открыть страницу загрузки (lmstudio.ai)
en.Running=LinArt Wissen is still running. Please close it and click OK.
de.Running=LinArt Wissen läuft noch. Bitte schließen und auf OK klicken.
ru.Running=LinArt Wissen ещё запущен. Закройте программу и нажмите OK.
en.DelData=Also delete the search index and the settings?%n%nYour documents are not touched.
de.DelData=Auch den Suchindex und die Einstellungen löschen?%n%nIhre Dokumente bleiben unberührt.
ru.DelData=Удалить также поисковую базу и настройки?%n%nСами документы не затрагиваются.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\LinArtWissen\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\models\bge-m3-onnx\*"; DestDir: "{app}\models\bge-m3-onnx"; Flags: ignoreversion nocompression
Source: "..\LICENSE"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:Launch}"; Flags: nowait postinstall skipifsilent
Filename: "https://lmstudio.ai/download"; Description: "{cm:GetLM}"; Flags: shellexec nowait postinstall skipifsilent unchecked; Check: NoLMStudio

[UninstallRun]
; the weekly check, if it was turned on in the program
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""LinArt Wissen Check"" /F"; Flags: runhidden; RunOnceId: "WissenCheck"

[Code]
var
  FolderPage: TInputDirWizardPage;

function DataDir: String;
begin
  Result := ExpandConstant('{localappdata}\{#AppName}');
end;

function NoLMStudio: Boolean;
begin
  Result := not DirExists(ExpandConstant('{localappdata}\Programs\LM Studio'))
    and not DirExists(ExpandConstant('{%USERPROFILE}\.lmstudio'))
    and not DirExists(ExpandConstant('{commonpf}\LM Studio'));
end;

function WaitClosed: Boolean;
begin
  Result := True;
  while CheckForMutexes('LinArtWissenApp') do
    if SuppressibleMsgBox(CustomMessage('Running'), mbInformation, MB_OKCANCEL, IDCANCEL) = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
end;

function InitializeSetup: Boolean;
begin
  Result := WaitClosed;
end;

procedure InitializeWizard;
begin
  WizardForm.WelcomeLabel2.Caption := CustomMessage('Welcome');
  FolderPage := CreateInputDirPage(wpWelcome, CustomMessage('FolderTitle'), CustomMessage('FolderSub'),
    CustomMessage('FolderText'), False, 'LinArt Wissen');
  FolderPage.Add('');
  FolderPage.Values[0] := ExpandConstant('{param:DOCS|{userdocs}\LinArt Wissen}');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  { an update keeps the folders that are already set up in the program }
  Result := (PageID = FolderPage.ID) and FileExists(DataDir + '\config.json');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Lines: TArrayOfString;
begin
  if (CurStep = ssPostInstall) and not FileExists(DataDir + '\config.json') then
  begin
    ForceDirectories(DataDir);
    ForceDirectories(FolderPage.Values[0]);
    SetArrayLength(Lines, 1);
    Lines[0] := FolderPage.Values[0];
    SaveStringsToUTF8File(DataDir + '\first_folder.txt', Lines, False);
  end;
end;

function InitializeUninstall: Boolean;
begin
  Result := WaitClosed;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(DataDir) then
    if SuppressibleMsgBox(CustomMessage('DelData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(DataDir, True, True, True);
end;
