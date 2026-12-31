; NoseOut 설치 파일. scripts/build_installer.py가 아래 값을 /D로 넘겨 Inno Setup 7.1.1로 만든다.
; 동작 설명은 docs/installer.md에 있다.
;
; 파일을 바로 덮어쓰지 않는다. 모두 {app}\.setup\new에 풀고 다 풀린 뒤에 이름을 바꿔 제자리에 넣는다.
; 그래서 취소·오류·강제 종료가 나도 전에 쓰던 버전이 그대로 남고, 옛 버전에만 있던 파일은 섞이지 않는다.

#ifndef AppVersion
  #error "scripts/build_installer.py로 만드세요."
#endif
; 아래 이름들은 테스트에서만 바꾼다. 실제 설치와 겹치지 않는 이름으로 같은 스크립트를 시험한다.
#ifndef AppName
  #define AppName "NoseOut"
#endif
#ifndef AppExe
  #define AppExe "NoseOut.exe"
#endif
#ifndef NeedBytes
  #define NeedBytes PayloadBytes
#endif
#ifndef RuntimeUrl
  #define RuntimeUrl "https://aka.ms/vc14/vc_redist.x64.exe"
#endif
#define ListFile "installed-files.txt"
; 앱이 처음 켜질 때 만드는 런타임 사본(runtime_setup.py)의 이름 앞부분
#define RuntimeCopies "_internal\numpy.libs\msvcp140-"

[Setup]
AppId={#AppName}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=hyun003
AppPublisherURL=https://github.com/hyun003/NoseOut
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} 설치
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
SetupIconFile={#IconFile}

SetupArchitecture=x64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000

; 현재 사용자에게만 설치한다. 관리자 권한은 Microsoft 런타임을 설치할 때만 묻는다.
PrivilegesRequired=lowest
DefaultDirName={userpf}\{#AppName}
UsePreviousAppDir=yes
DirExistsWarning=no
AllowNetworkDrive=no
AllowUNCPath=no
UninstallFilesDir={app}\uninstall
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}

DisableWelcomePage=yes
DisableDirPage=no
DisableProgramGroupPage=yes
DisableReadyPage=no
DisableReadyMemo=yes
WizardStyle=modern dynamic
WizardImageFile=
WizardSmallImageFile=

; 앱이 켜져 있는지는 [Code]에서 확인한다.
CloseApplications=no
RestartApplications=no
SetupMutex={#AppName}Setup
; 설치 프로그램에서 켠 앱이 이 제한을 물려받으면 연결된 폴더(junction)를 읽지 못한다.
RedirectionGuard=no
SetupLogging=yes

Compression={#Compression}
SolidCompression=no
LZMAUseSeparateProcess=yes
#ifdef CompressThreads
LZMANumBlockThreads={#CompressThreads}
#endif

[Languages]
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"

[Messages]
SetupAppTitle={#AppName} 설치
SetupWindowTitle=%1 설치
UninstallAppTitle={#AppName} 제거
ButtonFinish=마침(&F)
SetupAlreadyRunning={#AppName} 설치 창이 이미 열려 있습니다.
WindowsVersionNotSupported={#AppName}은 Windows 11에서 쓸 수 있습니다.
OnlyOnTheseArchitectures={#AppName}은 64비트(x64) Windows 11에서 쓸 수 있습니다.
ExitSetupMessage=설치를 그만둘까요?%n%n지금까지 바꾼 것은 되돌립니다.
WizardSelectDir=설치할 폴더
SelectDirDesc=[name/ver] 버전을 현재 사용자 계정에 설치합니다.
SelectDirLabel3=바꾸지 않아도 됩니다.
WizardReady=업데이트
ReadyLabel1=
ReadyLabel2a=
ReadyLabel2b=
WizardPreparing=설치 준비
PreparingDesc=설치할 준비를 하고 있습니다.
WizardInstalling=설치 중
InstallingLabel=끝날 때까지 기다려 주세요.
StatusExtractFiles=파일을 푸는 중...
StatusCreateIcons=바로 가기를 만드는 중...
StatusRollback=바꾼 것을 되돌리는 중...
SetupAborted=설치를 마치지 못했습니다.%n%n바꾼 것은 되돌렸습니다.
FinishedHeadingLabel=설치를 마쳤습니다
FinishedLabelNoIcons=시작 메뉴에서 [name]을 열 수 있습니다.%n제거는 Windows 설정의 [앱 > 설치된 앱]에서 합니다.
FinishedLabel=시작 메뉴에서 [name]을 열 수 있습니다.%n제거는 Windows 설정의 [앱 > 설치된 앱]에서 합니다.
ClickFinish=
ConfirmUninstall=%1을 제거할까요?%n%n검색하던 내 파일은 그대로 남습니다.
UninstallStatusLabel=%1을 제거하고 있습니다.
UninstalledAll=%1을 제거했습니다.
UninstalledMost=%1을 제거했습니다.%n%n직접 넣은 파일이나 다른 프로그램이 쓰고 있는 파일은 설치 폴더에 남아 있습니다.
StatusUninstalling=%1을 제거하는 중...

[Dirs]
; 먼저 만들어 둔 빈 폴더에 설치했더라도 제거할 때 비어 있으면 지운다.
Name: "{app}"; Flags: uninsalwaysuninstall
Name: "{app}\uninstall"; Flags: uninsalwaysuninstall
Name: "{app}\.setup"; Attribs: hidden; Flags: uninsneveruninstall

[Files]
; 자리를 옮기는 파일이라 Inno의 제거 기록에 넣지 않는다. 제거는 installed-files.txt를 보고 [Code]에서 한다.
Source: "{#BundleDir}\*"; DestDir: "{app}\.setup\new"; Flags: recursesubdirs ignoreversion uninsneveruninstall
Source: "{#ListSource}"; DestDir: "{app}\.setup\new"; DestName: "{#ListFile}"; Flags: ignoreversion uninsneveruninstall

[Icons]
; {code:NewVersionExe}가 새 버전을 제자리에 넣는다. 실패하면 Abort로 설치 전체를 되돌린다.
Name: "{userprograms}\{#AppName}"; Filename: "{code:NewVersionExe}"; WorkingDir: "{app}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Check: WantsDesktopIcon

[Run]
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Description: "{#AppName} 실행"; Flags: postinstall nowait skipifsilent

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  ApprovedKey = 'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run';
  MaxAppDir = 100;

  WM_QUERYENDSESSION = $11;
  WM_ENDSESSION = $16;
  ENDSESSION_CLOSEAPP = 1;
  SMTO_ABORTIFHUNG = 2;
  ERROR_CANCELLED = 1223;

#ifdef Testing
  CloseSeconds = 4;
  RetrySeconds = 3;
#else
  CloseSeconds = 20;
  RetrySeconds = 15;       // 다른 프로그램이 잠깐 붙든 파일을 기다리는 시간
#endif

  // InstallRuntime의 결과
  rtDone = 0;
  rtStopped = 1;
  rtOffline = 2;
  rtUntrusted = 3;
  rtDeclined = 4;
  rtRestart = 5;
  rtFailed = 6;

var
  AppDir: String;             // 설치(제거)하는 폴더. 끝에 \를 붙이지 않는다.
  Updating: Boolean;          // 이미 설치된 것을 덮어 설치하는가
  HadStartMenu, HadDesktop: Boolean;
  AppDirExisted, Started, Swapped, Done: Boolean;
  DesktopCheck: TNewCheckBox;
  FolderNote, UpdateText, UpdateNote: TNewStaticText;
  UpdateTitle: String;
  DownloadPage: TDownloadWizardPage;
  WaitPage: TOutputMarqueeProgressWizardPage;

function LocalAlloc(Flags: UINT; Bytes: SIZE_T): INT_PTR;
external 'LocalAlloc@kernel32.dll stdcall';
function LocalFree(P: INT_PTR): INT_PTR;
external 'LocalFree@kernel32.dll stdcall';
procedure PutDWORD(Target: INT_PTR; var Value: DWORD; Size: SIZE_T);
external 'RtlMoveMemory@kernel32.dll stdcall';
procedure PutPointer(Target: INT_PTR; var Value: INT_PTR; Size: SIZE_T);
external 'RtlMoveMemory@kernel32.dll stdcall';
procedure GetDWORD(var Value: DWORD; Source: INT_PTR; Size: SIZE_T);
external 'RtlMoveMemory@kernel32.dll stdcall';
procedure GetPointer(var Value: INT_PTR; Source: INT_PTR; Size: SIZE_T);
external 'RtlMoveMemory@kernel32.dll stdcall';
function PutText(Target: INT_PTR; Source: String): INT_PTR;
external 'lstrcpyW@kernel32.dll stdcall';

function EnumProcesses(Ids: INT_PTR; Bytes: DWORD; var Used: DWORD): BOOL;
external 'K32EnumProcesses@kernel32.dll stdcall';
function OpenProcess(Access: DWORD; Inherit: BOOL; Id: DWORD): THandle;
external 'OpenProcess@kernel32.dll stdcall';
function QueryFullProcessImageName(Process: THandle; Flags: DWORD; Name: String; var Size: DWORD): BOOL;
external 'QueryFullProcessImageNameW@kernel32.dll stdcall';
function TerminateProcess(Process: THandle; ExitCode: UINT): BOOL;
external 'TerminateProcess@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL;
external 'CloseHandle@kernel32.dll stdcall';
function FindWindowEx(Parent, After: HWND; ClassName, Title: INT_PTR): HWND;
external 'FindWindowExW@user32.dll stdcall';
function GetWindowThreadProcessId(Wnd: HWND; var Id: DWORD): DWORD;
external 'GetWindowThreadProcessId@user32.dll stdcall';
function SendMessageTimeout(Wnd: HWND; Msg: UINT; W: WPARAM; L: LPARAM; Flags, Timeout: UINT; var Reply: DWORD_PTR): LRESULT;
external 'SendMessageTimeoutW@user32.dll stdcall';
function CreateFile(Name: String; Access, Share: DWORD; Security: INT_PTR; Creation, Flags: DWORD; Template: THandle): THandle;
external 'CreateFileW@kernel32.dll stdcall';
function GetFileAttributes(Name: String): DWORD;
external 'GetFileAttributesW@kernel32.dll stdcall';

function WinVerifyTrust(Wnd, Action, Data: INT_PTR): LONG;
external 'WinVerifyTrust@wintrust.dll stdcall delayload';
function WTHelperProvDataFromStateData(State: INT_PTR): INT_PTR;
external 'WTHelperProvDataFromStateData@wintrust.dll stdcall delayload';
function WTHelperGetProvSignerFromChain(Data: INT_PTR; Signer: DWORD; Counter: BOOL; CounterIndex: DWORD): INT_PTR;
external 'WTHelperGetProvSignerFromChain@wintrust.dll stdcall delayload';
function WTHelperGetProvCertFromChain(Signer: INT_PTR; Index: DWORD): INT_PTR;
external 'WTHelperGetProvCertFromChain@wintrust.dll stdcall delayload';
function CertGetNameString(Cert: INT_PTR; Kind, Flags: DWORD; Oid: AnsiString; Name: String; Size: DWORD): DWORD;
external 'CertGetNameStringW@crypt32.dll stdcall delayload';

#ifdef Testing
function GetCurrentProcess: THandle;
external 'GetCurrentProcess@kernel32.dll stdcall';

var
  TestMoves: Integer;

// 테스트용 설치 파일에만 있다. /TESTKILLAFTER=n이면 이름을 n번 바꾼 뒤 스스로 강제 종료한다.
procedure TestPoint;
begin
  TestMoves := TestMoves + 1;
  if TestMoves = StrToIntDef(ExpandConstant('{param:testkillafter|0}'), 0) then
    TerminateProcess(GetCurrentProcess, 99);
end;

// /TESTKILLCOPY=1이면 파일을 절반쯤 풀었을 때 강제 종료한다.
procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if (ExpandConstant('{param:testkillcopy|0}') = '1') and (CurProgress > MaxProgress div 2) then
    TerminateProcess(GetCurrentProcess, 99);
end;
#endif

// ---------------------------------------------------------------- 공통

function HasSwitch(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then
      Result := True;
end;

function Exists(const Path: String): Boolean;
begin
  Result := FileExists(Path) or DirExists(Path);
end;

function IsLink(const Path: String): Boolean;
var
  Attributes: DWORD;
begin
  Attributes := GetFileAttributes(Path);
  Result := (Attributes <> $FFFFFFFF) and ((Attributes and $400) <> 0);
end;

function Staging(const Path: String): String;
begin
  Result := AppDir + '\.setup\' + Path;
end;

function DataDir: String;
begin
  Result := ExpandConstant('{localappdata}\{#AppName}');
end;

// 필요한 공간은 올리고 남은 공간은 내려서 적는다.
function Gigabytes(const Bytes: Int64; const RoundUp: Boolean): String;
var
  Tenths: Int64;
begin
  Tenths := Bytes * 10;
  if RoundUp then
    Tenths := Tenths + 1073741823;
  Tenths := Tenths div 1073741824;
  Result := IntToStr(Tenths div 10) + '.' + IntToStr(Tenths mod 10) + 'GB';
end;

function Ask(const Title, Text, Yes, No: String): Boolean;
begin
  Result := SuppressibleTaskDialogMsgBox(Title, Text, mbInformation, MB_OKCANCEL, [Yes, No], 0, IDCANCEL) = IDOK;
end;

function AskRetry(const Title, Text: String): Boolean;
begin
  Result := SuppressibleTaskDialogMsgBox(Title, Text, mbError, MB_RETRYCANCEL, ['다시 시도', '취소'], 0, IDCANCEL) = IDRETRY;
end;

procedure Tell(const Title, Text: String);
begin
  Log(Title + ': ' + Text);
  SuppressibleTaskDialogMsgBox(Title, Text, mbError, MB_OK, ['확인'], 0, IDOK);
end;

// ---------------------------------------------------------------- 설치한 파일의 목록

// 첫 줄은 "NoseOut|버전", 나머지는 "크기|설치 폴더에서의 경로". 우리가 지워도 되는 파일은 이 목록에 있는 것뿐이다.
function ReadList(const FileName: String; const Paths, Sizes: TStringList; var Version: String): Boolean;
var
  Lines: TArrayOfString;
  I, P: Integer;
  Path: String;
begin
  Result := False;
  Version := '';
  Paths.Clear;
  Sizes.Clear;
  if not LoadStringsFromFile(FileName, Lines) then
    Exit;
  if (GetArrayLength(Lines) < 2) or (Pos('{#AppName}|', Lines[0]) <> 1) then
    Exit;
  Version := Copy(Lines[0], Length('{#AppName}|') + 1, 50);
  for I := 1 to GetArrayLength(Lines) - 1 do begin
    if Lines[I] = '' then
      Continue;
    P := Pos('|', Lines[I]);
    Path := Copy(Lines[I], P + 1, Length(Lines[I]));
    if (P < 2) or (Path = '') or (Path[1] = '\') or (Pos(':', Path) > 0) or (Pos('/', Path) > 0) or
       (Pos('\..\', '\' + Path + '\') > 0) then begin
      Log('잘못된 목록: ' + Lines[I]);
      Paths.Clear;
      Exit;
    end;
    Sizes.Add(Copy(Lines[I], 1, P - 1));
    Paths.Add(Path);
  end;
  Result := Paths.Count > 0;
end;

// 한 번에 옮기는 단위. models와 vendor에는 나중에 받은 부품이 함께 있으므로 그 아래에서 나눈다.
function UnitOf(const Path: String): String;
var
  P: Integer;
  First, Rest: String;
begin
  Result := Path;
  P := Pos('\', Path);
  if P = 0 then
    Exit;
  First := Copy(Path, 1, P - 1);
  Rest := Copy(Path, P + 1, Length(Path));
  if (CompareText(First, 'models') = 0) or (CompareText(First, 'vendor') = 0) then begin
    P := Pos('\', Rest);
    if P > 0 then
      Result := First + '\' + Copy(Rest, 1, P - 1);
  end else
    Result := First;
end;

procedure AddUnits(const Units, Paths: TStringList);
var
  I: Integer;
  Name: String;
begin
  for I := 0 to Paths.Count - 1 do begin
    Name := UnitOf(Paths[I]);
    if Units.IndexOf(Name) < 0 then
      Units.Add(Name);
  end;
end;

// 폴더를 훑어 같은 단위로 나눈다.
procedure ScanUnits(const Units: TStringList; const Folder: String);
var
  Find, Child: TFindRec;
begin
  if FindFirst(Folder + '\*', Find) then
    try
      repeat
        if (Find.Name = '.') or (Find.Name = '..') then
          Continue;
        if (CompareText(Find.Name, 'models') = 0) or (CompareText(Find.Name, 'vendor') = 0) then begin
          if FindFirst(Folder + '\' + Find.Name + '\*', Child) then
            try
              repeat
                if (Child.Name <> '.') and (Child.Name <> '..') then
                  Units.Add(Find.Name + '\' + Child.Name);
              until not FindNext(Child);
            finally
              FindClose(Child);
            end;
        end else
          Units.Add(Find.Name);
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

function Move(const Source, Target: String): Boolean;
var
  I: Integer;
begin
  ForceDirectories(ExtractFileDir(Target));
  Result := False;
  // 백신이나 탐색기가 잠깐 열어 둔 파일은 조금 기다리면 풀린다.
  for I := 1 to RetrySeconds * 4 do begin
    Result := RenameFile(Source, Target);
    if Result then
      Break;
    Sleep(250);
  end;
  if not Result then
    Log('옮기지 못함: ' + Source + ' -> ' + Target);
#ifdef Testing
  TestPoint;
#endif
end;

// 파일이 있던 폴더를 아래에서부터 비어 있을 때만 지운다.
procedure RemoveEmptyParents(const Root, Path: String);
var
  Folder: String;
begin
  Folder := ExtractFileDir(Path);
  while Folder <> '' do begin
    if not RemoveDir(Root + '\' + Folder) then
      Break;
    Folder := ExtractFileDir(Folder);
  end;
end;

// 목록에 있는 파일과, 앱이 실행되면서 만든 런타임 사본만 지운다.
// 방금 닫은 앱의 DLL은 백신이나 Windows가 잠깐 더 붙들고 있을 수 있어 조금 기다리며 다시 지운다.
// 끝내 못 지운 파일이 있으면 목록도 남겨서 다음 설치나 제거가 우리 파일인 것을 알게 한다.
function DeleteListed(const Root: String; const Paths: TStringList): Boolean;
var
  I, Tries: Integer;
  Path: String;
begin
  for Tries := 1 to RetrySeconds * 4 do begin
    Result := DelTree(Root + '\{#RuntimeCopies}*', False, True, False);
    for I := 0 to Paths.Count - 1 do begin
      Path := Root + '\' + Paths[I];
      if FileExists(Path) and not DeleteFile(Path) then begin
        if Result then
          Log('아직 지우지 못함: ' + Path);
        Result := False;
      end;
    end;
    if Result then
      Break;
    Sleep(250);
  end;
  if Result then
    DeleteFile(Root + '\{#ListFile}');
  RemoveEmptyParents(Root, '{#RuntimeCopies}');
  for I := 0 to Paths.Count - 1 do
    RemoveEmptyParents(Root, Paths[I]);
end;

// ---------------------------------------------------------------- 새 버전으로 바꾸기와 되돌리기

// 새 버전을 물리고 옛 버전을 제자리에 돌려놓는다. 도중에 끊긴 설치를 다음 실행에서 되돌릴 때도 쓴다.
// 옮긴 파일은 .setup\new에 남아 있지 않으므로, 지금 있는 파일만 보고도 어디까지 바꿨는지 알 수 있다.
function RollBack: Boolean;
var
  Paths, Sizes, NewUnits, OldUnits, Saved: TStringList;
  Version, Name: String;
  I: Integer;
begin
  Result := True;
  Paths := TStringList.Create;
  Sizes := TStringList.Create;
  NewUnits := TStringList.Create;
  OldUnits := TStringList.Create;
  Saved := TStringList.Create;
  try
    if Swapped then
      Move(AppDir + '\{#ListFile}', Staging('new\{#ListFile}'));
    // .setup\old는 바꾸기 직전에 만든다. 없으면 제자리의 파일은 아직 하나도 건드리지 않았다.
    if DirExists(Staging('old')) then begin
      ScanUnits(Saved, Staging('old'));
      if ReadList(AppDir + '\{#ListFile}', Paths, Sizes, Version) or
         ReadList(Staging('old\{#ListFile}'), Paths, Sizes, Version) then
        AddUnits(OldUnits, Paths);
      ReadList(Staging('new\{#ListFile}'), Paths, Sizes, Version);
      AddUnits(NewUnits, Paths);
      for I := 0 to NewUnits.Count - 1 do begin
        Name := NewUnits[I];
        // 제자리에 있는 것이 새 버전인가: 새 버전 자리에는 없고, 옛 버전의 것은 이미 옮겼거나 원래 없었다.
        if Exists(AppDir + '\' + Name) and not Exists(Staging('new\' + Name)) and
           ((Saved.IndexOf(Name) >= 0) or (OldUnits.IndexOf(Name) < 0)) then
          Result := Move(AppDir + '\' + Name, Staging('new\' + Name)) and Result;
      end;
      for I := 0 to Saved.Count - 1 do
        Result := Move(Staging('old\' + Saved[I]), AppDir + '\' + Saved[I]) and Result;
    end;
    Swapped := False;
    if Result then
      DelTree(AppDir + '\.setup', True, True, True)
    else
      Log('되돌리지 못한 파일이 있음');
  finally
    Paths.Free;
    Sizes.Free;
    NewUnits.Free;
    OldUnits.Free;
    Saved.Free;
  end;
end;

// 옛 버전 자리에 있던 것 가운데 우리 목록(Ours)에 없는 파일은 사용자의 것이다. 제자리에 돌려놓는다.
procedure KeepUserFiles(const Folder: String; const Ours: TStringList);
var
  Find: TFindRec;
  Source, Target, Path: String;
begin
  if not FindFirst(Staging('old') + Folder + '\*', Find) then
    Exit;
  try
    repeat
      if (Find.Name = '.') or (Find.Name = '..') then
        Continue;
      Path := Folder + '\' + Find.Name;
      Source := Staging('old') + Path;
      Target := AppDir + Path;
      // 아직 지우지 못한 옛 버전의 파일은 .setup\old에 둔다.
      if (Ours.IndexOf(Copy(Path, 2, Length(Path))) >= 0) or (CompareText(Path, '\{#ListFile}') = 0) or
         (Pos(Lowercase('\{#RuntimeCopies}'), Lowercase(Path)) = 1) then
        Continue;
      if ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and DirExists(Target) and not IsLink(Source) then begin
        KeepUserFiles(Path, Ours);
        RemoveDir(Source);
      end else begin
        if Exists(Target) then
          Target := Target + '.이전';
        Log('사용자 파일을 남김: ' + Target);
        Move(Source, Target);
      end;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// 새 버전이 자리를 잡은 뒤 옛 버전을 지운다. 여기서 못 지운 것은 다음 설치나 제거 때 지운다.
procedure RemoveOldVersion;
var
  Paths, Sizes: TStringList;
  Version: String;
begin
  Paths := TStringList.Create;
  Sizes := TStringList.Create;
  try
    if DirExists(Staging('old')) then begin
      if not ReadList(Staging('old\{#ListFile}'), Paths, Sizes, Version) then
        ReadList(AppDir + '\{#ListFile}', Paths, Sizes, Version);
      DeleteListed(Staging('old'), Paths);
      KeepUserFiles('', Paths);
      RemoveDir(Staging('old'));
    end;
    DelTree(Staging('new'), True, True, True);
    RemoveDir(AppDir + '\.setup');
  finally
    Paths.Free;
    Sizes.Free;
  end;
end;

// 앞선 설치가 도중에 끊겼으면 정리한다. 바꾸던 중이었으면 옛 버전으로 되돌린다.
function CleanInterrupted: Boolean;
begin
  Result := True;
  if DirExists(AppDir + '\.setup') then begin
    Log('끊긴 설치를 정리함');
    // 목록은 맨 나중에 옮기므로, .setup\new에 목록이 없고 .setup\old만 있으면 새 버전이 다 들어간 뒤에 끊긴 것이다.
    if DirExists(Staging('old')) and not FileExists(Staging('new\{#ListFile}')) then
      RemoveOldVersion
    else
      Result := RollBack;
  end;
  DelTree(AppDir + '\uninstall\is-*.tmp', False, True, False);
  if not Updating then begin
    DelTree(AppDir + '\uninstall\unins???.*', False, True, False);
    RemoveDir(AppDir + '\uninstall');
  end;
end;

// ---------------------------------------------------------------- 켜져 있는 앱

function ProcessPath(const Id: DWORD): String;
var
  Process: THandle;
  Size: DWORD;
begin
  Result := '';
  Process := OpenProcess($1000, False, Id);     // PROCESS_QUERY_LIMITED_INFORMATION
  if Process = 0 then
    Exit;
  try
    Size := 2000;
    SetLength(Result, Size);
    if QueryFullProcessImageName(Process, 0, Result, Size) then
      SetLength(Result, Size)
    else
      Result := '';
  finally
    CloseHandle(Process);
  end;
end;

// 켜진 앱은 설정 폴더의 app.lock을 쓰기 공유 없이 열어 둔다. 파일의 첫 줄이 그 프로세스 번호다.
function LockOwner(var Held: Boolean): DWORD;
var
  Name: String;
  Handle: THandle;
  Text: AnsiString;
  P: Integer;
begin
  Result := 0;
  Held := False;
  Name := DataDir + '\app.lock';
  if not FileExists(Name) then
    Exit;
  Handle := CreateFile(Name, $40000000, 7, 0, 3, 0, 0);     // GENERIC_WRITE, 모든 공유, OPEN_EXISTING
  if Handle <> THandle(-1) then begin
    CloseHandle(Handle);
    Exit;
  end;
  Held := True;
  if LoadStringFromLockedFile(Name, Text) then begin
    P := Pos(#10, Text);
    if P > 0 then
      Result := StrToIntDef(Trim(String(Copy(Text, 1, P - 1))), 0);
  end;
end;

// Apps: 이 폴더의 앱과 설정을 쓰고 있는 다른 폴더의 앱(전에 ZIP으로 쓰던 것). Parts: 이 폴더의 엔진 등.
procedure FindRunning(const Apps, Parts: TStringList);
var
  Buffer: INT_PTR;
  Used, I, Id, Owner: DWORD;
  Path: String;
  Held: Boolean;
begin
  Apps.Clear;
  Parts.Clear;
  Owner := LockOwner(Held);
  Buffer := LocalAlloc($40, 65536);
  try
    if EnumProcesses(Buffer, 65536, Used) then
      for I := 0 to (Used div 4) - 1 do begin
        GetDWORD(Id, Buffer + I * 4, 4);
        Path := ProcessPath(Id);
        if Path = '' then
          Continue;
        if CompareText(Path, AppDir + '\{#AppExe}') = 0 then
          Apps.Add(IntToStr(Id))
        else if CompareText(Copy(Path, 1, Length(AppDir) + 1), AppDir + '\') = 0 then begin
          if CompareText(Copy(Path, Length(AppDir) + 2, 10), 'uninstall\') <> 0 then
            Parts.Add(IntToStr(Id));
        end else if (Id = Owner) and (CompareText(ExtractFileName(Path), '{#AppExe}') = 0) then
          Apps.Add(IntToStr(Id));
      end;
  finally
    LocalFree(Buffer);
  end;
  // 소스에서 실행한 앱처럼 이름을 확인할 수 없는 것이 설정을 쓰고 있다. 닫지는 못하고 알리기만 한다.
  if Held and (Apps.Count = 0) then
    Apps.Add('0');
end;

// Windows가 로그오프할 때와 같은 방법으로 닫아 달라고 한다. 앱은 트레이의 [종료]와 같은 순서로 끝난다.
function AskToClose(const Apps: TStringList): Boolean;
var
  Wnd: HWND;
  Id: DWORD;
  Reply: DWORD_PTR;
  Windows: TStringList;
  I: Integer;
begin
  Windows := TStringList.Create;
  try
    Wnd := FindWindowEx(0, 0, 0, 0);
    while Wnd <> 0 do begin
      GetWindowThreadProcessId(Wnd, Id);
      if Apps.IndexOf(IntToStr(Id)) >= 0 then
        Windows.Add(IntToStr(Wnd));
      Wnd := FindWindowEx(0, Wnd, 0, 0);
    end;
    Result := Windows.Count > 0;
    for I := 0 to Windows.Count - 1 do
      SendMessageTimeout(StrToInt64(Windows[I]), WM_QUERYENDSESSION, 0, ENDSESSION_CLOSEAPP, SMTO_ABORTIFHUNG, 3000, Reply);
    for I := 0 to Windows.Count - 1 do
      SendMessageTimeout(StrToInt64(Windows[I]), WM_ENDSESSION, 1, ENDSESSION_CLOSEAPP, SMTO_ABORTIFHUNG, 3000, Reply);
  finally
    Windows.Free;
  end;
end;

procedure EndProcesses(const Ids: TStringList);
var
  I: Integer;
  Process: THandle;
begin
  for I := 0 to Ids.Count - 1 do begin
    Process := OpenProcess(1, False, StrToIntDef(Ids[I], 0));
    if Process <> 0 then begin
      Log('남은 프로세스를 끝냄: ' + Ids[I]);
      TerminateProcess(Process, 1);
      CloseHandle(Process);
    end;
  end;
end;

function WaitClosed(const Apps, Parts: TStringList; const Seconds: Integer): Boolean;
var
  I: Integer;
begin
  for I := 1 to Seconds * 5 do begin
    FindRunning(Apps, Parts);
    if (Apps.Count = 0) and (Parts.Count = 0) then
      Break;
    if WaitPage <> nil then
      WaitPage.Animate;
    Sleep(200);
  end;
  Result := (Apps.Count = 0) and (Parts.Count = 0);
end;

function CloseAndWait(const Apps, Parts: TStringList): Boolean;
begin
  if WaitPage <> nil then
    WaitPage.Show;
  try
    if Apps.Count > 0 then begin
      AskToClose(Apps);
      WaitClosed(Apps, Parts, CloseSeconds);
    end else
      WaitClosed(Apps, Parts, 3);
    if Parts.Count > 0 then begin
      // 앱은 끝났는데 엔진만 남았다. 이 폴더의 실행 파일로 뜬 것만 끝낸다.
      if Apps.Count = 0 then
        EndProcesses(Parts);
      WaitClosed(Apps, Parts, 5);
    end;
    // 창도 없이 남은 앱의 도우미도 끝낸다. 창이 있는 앱은 끝내지 않는다.
    if (Apps.Count > 0) and (Apps[0] <> '0') and not AskToClose(Apps) then begin
      EndProcesses(Apps);
      WaitClosed(Apps, Parts, 5);
    end;
    Result := (Apps.Count = 0) and (Parts.Count = 0);
  finally
    if WaitPage <> nil then
      WaitPage.Hide;
  end;
end;

function EnsureClosed(const Reason: String; const Silent: Boolean): Boolean;
var
  Apps, Parts: TStringList;
begin
  Result := False;
  Apps := TStringList.Create;
  Parts := TStringList.Create;
  try
    FindRunning(Apps, Parts);
    if Apps.Count > 0 then begin
      if HasSwitch('/CLOSEAPPLICATIONS') then
        Log('{#AppName}을 닫음(/CLOSEAPPLICATIONS)')
      else if Silent then begin
        Log('{#AppName}이 켜져 있어 멈춤. /CLOSEAPPLICATIONS를 쓰면 닫고 계속한다.');
        Exit;
      end else if not Ask('{#AppName}이 켜져 있습니다', Reason, '닫고 계속', '취소') then
        Exit;
    end;
    while (Apps.Count > 0) or (Parts.Count > 0) do begin
      if CloseAndWait(Apps, Parts) then
        Break;
      if Silent or not AskRetry('{#AppName}이 아직 닫히지 않았습니다',
          '작업 표시줄 오른쪽 끝의 알림 영역에서 {#AppName} 아이콘을 오른쪽 클릭하고 [종료]를 누르세요. ' +
          '그다음 [다시 시도]를 누르세요.') then
        Exit;
      FindRunning(Apps, Parts);
    end;
    Result := True;
  finally
    Apps.Free;
    Parts.Free;
  end;
end;

// ---------------------------------------------------------------- Microsoft Visual C++ 런타임

function RuntimeFolder: String;
begin
  Result := ExpandConstant('{sys}');
#ifdef Testing
  Result := ExpandConstant('{param:testruntime|{sys}}');
#endif
end;

// 앱(runtime_setup.py)과 같은 기준: System32의 다섯 파일이 모두 14.44 이상이어야 한다.
function RuntimeReady: Boolean;
var
  Names: TArrayOfString;
  I: Integer;
  Major, Minor: Cardinal;
begin
  Names := ['vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll'];
  Result := True;
  for I := 0 to GetArrayLength(Names) - 1 do
    if not GetVersionNumbers(RuntimeFolder + '\' + Names[I], Major, Minor) or (Major < (14 shl 16) or 44) then
      Result := False;
end;

// Windows의 서명 확인(WinVerifyTrust)을 통과했고, 서명한 곳이 Microsoft Corporation인가.
// 구조체는 64비트 배치 그대로 메모리에 적는다(이 설치 프로그램은 x64로만 만든다).
function SignedByMicrosoft(const FileName: String): Boolean;
var
  Action, Path, Info, Data, Value, Signer, Cert: INT_PTR;
  Number: DWORD;
  Status: LONG;
  Company: String;
begin
  Result := False;
  Action := LocalAlloc($40, 16);
  Path := LocalAlloc($40, (Length(FileName) + 1) * 2);
  Info := LocalAlloc($40, 32);
  Data := LocalAlloc($40, 88);
  try
    // WINTRUST_ACTION_GENERIC_VERIFY_V2 {00AAC56B-CD44-11D0-8CC2-00C04FC295EE}
    Number := $00AAC56B; PutDWORD(Action, Number, 4);
    Number := $11D0CD44; PutDWORD(Action + 4, Number, 4);
    Number := $C000C28C; PutDWORD(Action + 8, Number, 4);
    Number := $EE95C24F; PutDWORD(Action + 12, Number, 4);
    PutText(Path, FileName);
    // WINTRUST_FILE_INFO
    Number := 32; PutDWORD(Info, Number, 4);
    PutPointer(Info + 8, Path, 8);
    // WINTRUST_DATA
    Number := 88; PutDWORD(Data, Number, 4);
    Number := 2; PutDWORD(Data + 24, Number, 4);      // WTD_UI_NONE
    Number := 1; PutDWORD(Data + 32, Number, 4);      // WTD_CHOICE_FILE
    PutPointer(Data + 40, Info, 8);
    Number := 1; PutDWORD(Data + 48, Number, 4);      // WTD_STATEACTION_VERIFY
    Status := WinVerifyTrust(-1, Action, Data);
    if Status = 0 then begin
      GetPointer(Value, Data + 56, 8);
      Value := WTHelperProvDataFromStateData(Value);
      if Value <> 0 then begin
        Signer := WTHelperGetProvSignerFromChain(Value, 0, False, 0);
        if Signer <> 0 then begin
          Cert := WTHelperGetProvCertFromChain(Signer, 0);
          if Cert <> 0 then begin
            GetPointer(Value, Cert + 8, 8);           // CRYPT_PROVIDER_CERT.pCert
            SetLength(Company, 256);
            // CERT_NAME_ATTR_TYPE, organizationName
            Number := CertGetNameString(Value, 3, 0, '2.5.4.10', Company, 256);
            if Number > 0 then
              SetLength(Company, Number - 1);
            Result := Company = 'Microsoft Corporation';
          end;
        end;
      end;
    end;
    Log(Format('서명 확인: %d, 서명한 곳: %s', [Status, Company]));
    Number := 2; PutDWORD(Data + 48, Number, 4);      // WTD_STATEACTION_CLOSE
    WinVerifyTrust(-1, Action, Data);
  finally
    LocalFree(Action);
    LocalFree(Path);
    LocalFree(Info);
    LocalFree(Data);
  end;
end;

function RuntimeFileTrusted(const FileName: String): Boolean;
var
  Major, Minor: Cardinal;
begin
  Result := SignedByMicrosoft(FileName) and GetVersionNumbers(FileName, Major, Minor) and (Major >= (14 shl 16) or 44);
end;

function InstallRuntime: Integer;
var
  FileName: String;
  Guard: TFileStream;
  Code: Integer;
begin
  FileName := ExpandConstant('{tmp}\vc_redist.x64.exe');
  DownloadPage.Clear;
  DownloadPage.Add('{#RuntimeUrl}', 'vc_redist.x64.exe', '');
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
    except
      Log('런타임을 받지 못함: ' + GetExceptionMessage);
      if DownloadPage.AbortedByUser then
        Result := rtStopped
      else
        Result := rtOffline;
      Exit;
    end;
  finally
    DownloadPage.Hide;
  end;

  // 확인한 뒤 실행할 때까지 파일이 바뀌지 않게 쓰기를 막아 둔다.
  Guard := TFileStream.Create(FileName, fmOpenRead or fmShareDenyWrite);
  try
    if not RuntimeFileTrusted(FileName) then begin
      Result := rtUntrusted;
      Exit;
    end;
    WaitPage.Show;
    try
      if not ShellExec('runas', FileName, '/install /passive /norestart', '', SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then begin
        Log(Format('런타임 설치를 시작하지 못함: %d', [Code]));
        if Code = ERROR_CANCELLED then
          Result := rtDeclined
        else
          Result := rtFailed;
        Exit;
      end;
    finally
      WaitPage.Hide;
    end;
  finally
    Guard.Free;
    DeleteFile(FileName);
  end;
  Log(Format('런타임 설치 종료 코드: %d', [Code]));
  if RuntimeReady then
    Result := rtDone
  else if (Code = 3010) or (Code = 1641) then
    Result := rtRestart
  else if Code = 1602 then
    Result := rtDeclined
  else
    Result := rtFailed;
end;

function EnsureRuntime: Boolean;
var
  Outcome: Integer;
  Title, Text: String;
begin
  Result := RuntimeReady;
  while not Result do begin
    WaitPage.SetText('Microsoft Visual C++ 런타임을 설치하고 있습니다.', '');
    Outcome := InstallRuntime;
    if Outcome = rtDone then begin
      Result := True;
      Exit;
    end;
    if Outcome = rtStopped then
      Exit;
    Text := '{#AppName}은 아직 설치하지 않았습니다.'#13#10#13#10;
    case Outcome of
      rtOffline: begin
        Title := 'Microsoft 런타임을 받지 못했습니다';
        Text := Text + '인터넷 연결을 확인하고 [다시 시도]를 누르세요.'#13#10#13#10 +
          '이 PC에서 인터넷을 쓸 수 없으면 다른 PC에서 아래 주소의 파일을 받아 옮긴 뒤 먼저 실행하세요. ' +
          '그다음 이 설치 파일을 다시 실행하면 됩니다.'#13#10'{#RuntimeUrl}';
      end;
      rtUntrusted: begin
        Title := '받은 런타임 파일을 확인하지 못했습니다';
        Text := Text + 'Microsoft가 서명한 14.44 이상의 파일이 아니어서 실행하지 않고 지웠습니다. ' +
          '회사나 학교 네트워크라면 다른 네트워크에서 [다시 시도]를 누르세요.';
      end;
      rtDeclined: begin
        Title := 'Microsoft 런타임을 설치하지 못했습니다';
        Text := Text + '권한을 묻는 창에서 [예]를 눌러야 설치할 수 있습니다. [다시 시도]를 누르면 다시 묻습니다.'#13#10#13#10 +
          '관리자 암호를 물으면 이 PC를 관리하는 사람에게 부탁하세요.';
      end;
      rtRestart: begin
        Tell('Windows를 다시 시작해야 합니다', 'Microsoft 런타임을 설치했고, Windows를 다시 시작해야 쓸 수 있습니다. ' +
          '다시 시작한 뒤 이 설치 파일을 다시 실행하세요.');
        Exit;
      end;
    else
      Title := 'Microsoft 런타임을 설치하지 못했습니다';
      Text := Text + '다른 프로그램을 설치하는 중이면 끝난 뒤 [다시 시도]를 누르세요.'#13#10#13#10 +
        '계속 안 되면 아래 주소의 파일을 직접 받아 설치하세요.'#13#10'{#RuntimeUrl}';
    end;
    if not AskRetry(Title, Text) then
      Exit;
    Result := RuntimeReady;
  end;
end;

// ---------------------------------------------------------------- 설치 화면

function WantsDesktopIcon: Boolean;
begin
  // 덮어 설치할 때는 있던 바로 가기만 새로 고친다.
  if Updating then
    Result := HadDesktop
  else
    Result := DesktopCheck.Checked;
end;

function IsOurs(const Folder: String): Boolean;
begin
  Result := FileExists(Folder + '\{#ListFile}') or DirExists(Folder + '\.setup');
end;

function IsEmptyFolder(const Folder: String): Boolean;
var
  Find: TFindRec;
begin
  Result := True;
  if FindFirst(Folder + '\*', Find) then
    try
      repeat
        if (Find.Name <> '.') and (Find.Name <> '..') then
          Result := False;
      until not Result or not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

function FreeBytes(const Folder: String; var Free: Int64): Boolean;
var
  Path: String;
  Total: Int64;
begin
  Path := Folder;
  while (Path <> '') and not DirExists(Path) and (Path <> ExtractFileDir(Path)) do
    Path := ExtractFileDir(Path);
  Result := (Path <> '') and GetSpaceOnDisk64(Path, Free, Total);
end;

function NeededBytes: Int64;
begin
  // 옛 버전은 새 버전이 자리를 잡은 뒤에 지우므로 덮어 설치할 때도 같은 공간이 필요하다.
  Result := StrToInt64('{#NeedBytes}') + 314572800;
end;

function CleanFolder(const Text: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Trim(Text));
end;

procedure ShowSpace;
var
  Free: Int64;
  Text: String;
begin
  Text := '필요한 공간 ' + Gigabytes(NeededBytes, True);
  if FreeBytes(CleanFolder(WizardForm.DirEdit.Text), Free) then
    Text := Text + ', 남은 공간 ' + Gigabytes(Free, False);
  WizardForm.DiskSpaceLabel.Caption := Text;
end;

procedure FolderChanged(Sender: TObject);
begin
  ShowSpace;
end;

function NewLabel(const Page: TNewNotebookPage; const Top: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := Page;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.Left := 0;
  Result.Top := Top;
  Result.Width := Page.Width;
  Result.Anchors := [akLeft, akTop, akRight];
end;

procedure InitializeWizard;
var
  Paths, Sizes: TStringList;
  OldVersion: String;
  Order: Integer;
  Old, New: Int64;
begin
  Updating := (WizardForm.PrevAppDir <> '') and IsOurs(CleanFolder(WizardForm.PrevAppDir));
  if Updating then
    WizardForm.DirEdit.Text := CleanFolder(WizardForm.PrevAppDir);
  HadStartMenu := FileExists(ExpandConstant('{userprograms}\{#AppName}.lnk'));
  HadDesktop := FileExists(ExpandConstant('{userdesktop}\{#AppName}.lnk'));

  DownloadPage := CreateDownloadPage('Microsoft 런타임 받기',
    '{#AppName}에 필요한 Microsoft Visual C++ 런타임을 Microsoft에서 받습니다.', nil);
  DownloadPage.ShowBaseNameInsteadOfUrl := True;
  WaitPage := CreateOutputMarqueeProgressPage('준비 중', '설치를 준비하고 있습니다.');

  // 폴더 화면: 그림을 빼고 입력 칸, 공간, 바탕 화면 선택을 위에서부터 붙여 놓는다.
  WizardForm.SelectDirBitmapImage.Visible := False;
  WizardForm.SelectDirBrowseLabel.Visible := False;
  WizardForm.SelectDirLabel.Left := 0;
  WizardForm.SelectDirLabel.Width := WizardForm.SelectDirPage.Width;
  WizardForm.DirEdit.Top := WizardForm.SelectDirLabel.Top + ScaleY(24);
  WizardForm.DirBrowseButton.Top := WizardForm.DirEdit.Top - ScaleY(1);
  WizardForm.DirEdit.OnChange := @FolderChanged;
  WizardForm.DiskSpaceLabel.Top := WizardForm.DirEdit.Top + ScaleY(32);
  WizardForm.DiskSpaceLabel.Anchors := [akLeft, akTop, akRight];
  DesktopCheck := TNewCheckBox.Create(WizardForm);
  DesktopCheck.Parent := WizardForm.SelectDirPage;
  DesktopCheck.Top := WizardForm.DiskSpaceLabel.Top + ScaleY(32);
  DesktopCheck.Width := WizardForm.SelectDirPage.Width;
  DesktopCheck.Height := ScaleY(20);
  DesktopCheck.Caption := '바탕 화면에 바로 가기 만들기(&D)';
  DesktopCheck.Checked := ExpandConstant('{param:desktopicon|0}') = '1';
  FolderNote := NewLabel(WizardForm.SelectDirPage, DesktopCheck.Top + ScaleY(36));
  FolderNote.Height := ScaleY(64);

  // 업데이트 화면
  WizardForm.ReadyLabel.Visible := False;
  UpdateText := NewLabel(WizardForm.ReadyPage, 0);
  UpdateText.Height := ScaleY(80);
  UpdateNote := NewLabel(WizardForm.ReadyPage, ScaleY(90));
  UpdateNote.Height := ScaleY(64);
  if Updating then begin
    Paths := TStringList.Create;
    Sizes := TStringList.Create;
    try
      if not ReadList(CleanFolder(WizardForm.PrevAppDir) + '\{#ListFile}', Paths, Sizes, OldVersion) then
        OldVersion := '';
    finally
      Paths.Free;
      Sizes.Free;
    end;
    UpdateTitle := '{#AppVersion} 버전을 설치합니다.';
    if StrToVersion(OldVersion, Old) and StrToVersion('{#AppVersion}', New) then begin
      Order := ComparePackedVersion(Old, New);
      if Order = 0 then
        UpdateTitle := '{#AppVersion} 버전을 다시 설치합니다.'
      else if Order < 0 then
        UpdateTitle := OldVersion + ' 버전을 {#AppVersion} 버전으로 바꿉니다.'
      else
        UpdateTitle := '지금 설치된 ' + OldVersion + '보다 낮은 {#AppVersion} 버전으로 바꿉니다.';
    end;
    UpdateText.Caption := WizardForm.DirEdit.Text + #13#10#13#10 +
      '설정과 색인, 따로 받은 FFmpeg와 받아쓰기 부품은 그대로 둡니다.';
  end;

  // 설치 중 화면에는 임시 폴더의 파일 이름을 보여 줄 필요가 없다.
  WizardForm.FilenameLabel.Visible := False;
  // 마침 화면: 그림 자리를 없애고 왼쪽부터 쓴다.
  WizardForm.WizardBitmapImage2.Visible := False;
  WizardForm.FinishedHeadingLabel.Left := ScaleX(24);
  WizardForm.FinishedHeadingLabel.Width := WizardForm.FinishedPage.Width - ScaleX(48);
  WizardForm.FinishedLabel.Left := ScaleX(24);
  WizardForm.FinishedLabel.Width := WizardForm.FinishedPage.Width - ScaleX(48);
  WizardForm.RunList.Left := ScaleX(24);
  WizardForm.RunList.Width := WizardForm.FinishedPage.Width - ScaleX(48);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  // 처음 설치는 폴더 화면 하나, 덮어 설치는 업데이트 화면 하나만 거친다.
  Result := ((PageID = wpSelectDir) and Updating) or ((PageID = wpReady) and not Updating);
end;

procedure CurPageChanged(CurPageID: Integer);
var
  Note: String;
begin
  if (CurPageID = wpSelectDir) or (CurPageID = wpReady) then begin
    Note := '';
    if not RuntimeReady then
      Note := 'Microsoft Visual C++ 런타임이 없거나 오래되어 먼저 설치합니다(약 19MB). Microsoft에서 받으며, 이때 Windows가 권한을 묻습니다.';
    FolderNote.Caption := Note;
    UpdateNote.Caption := Note;
    if CurPageID = wpSelectDir then begin
      ShowSpace;
      WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
    end else begin
      WizardForm.PageDescriptionLabel.Caption := UpdateTitle;
      WizardForm.NextButton.Caption := '업데이트(&U)';
    end;
  end;
end;

function FolderAllowed: Boolean;
var
  Existed: Boolean;
begin
  Result := False;
  if Length(AppDir) > MaxAppDir then begin
    Tell('폴더 경로가 너무 깁니다', Format('%d자 이하인 폴더를 고르세요.', [MaxAppDir]));
    Exit;
  end;
  if DirExists(AppDir) and not IsOurs(AppDir) and not IsEmptyFolder(AppDir) then begin
    Tell('다른 파일이 있는 폴더입니다', '파일이 섞이지 않게 새 폴더나 빈 폴더를 고르세요. ' +
      '압축을 풀어 쓰던 {#AppName} 폴더에는 덮어 설치하지 않습니다. 설정과 색인은 다른 곳에 있어 그대로 이어집니다.'#13#10#13#10 + AppDir);
    Exit;
  end;
  Existed := DirExists(AppDir);
  Result := ForceDirectories(AppDir + '\.setup\check');
  RemoveDir(AppDir + '\.setup\check');
  if not IsOurs(AppDir) or IsEmptyFolder(AppDir + '\.setup') then
    RemoveDir(AppDir + '\.setup');
  if not Existed then
    RemoveDir(AppDir);
  if not Result then
    Tell('이 폴더에는 쓸 수 없습니다', '권한이 필요 없는 다른 폴더를 고르세요. 처음에 적혀 있던 폴더를 쓰면 됩니다.'#13#10#13#10 + AppDir);
end;

function SpaceEnough: Boolean;
var
  Free: Int64;
begin
  Result := not FreeBytes(AppDir, Free) or (Free >= NeededBytes);
  if not Result then
    Tell('디스크 공간이 모자랍니다', Format('%s 드라이브에 %s가 필요한데 %s 남아 있습니다. 공간을 비우거나 다른 드라이브의 폴더를 고르세요.', [
      ExtractFileDrive(AppDir), Gigabytes(NeededBytes, True), Gigabytes(Free, False)]));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  // 화면 없이 설치할 때는 건너뛴 화면에서도 불린다. 실제로 거치는 화면에서 한 번만 확인한다.
  Result := (Updating and (CurPageID <> wpReady)) or (not Updating and (CurPageID <> wpSelectDir));
  if Result then
    Exit;
  // 여기까지는 아무것도 바꾸지 않았다. 모자란 것을 모두 확인한 뒤에 설치를 시작한다.
  AppDir := CleanFolder(WizardForm.DirEdit.Text);
  if (Length(AppDir) < 4) or (Copy(AppDir, 2, 2) <> ':\') then begin
    Tell('폴더 경로가 올바르지 않습니다', 'C:\로 시작하는 전체 경로를 적거나 [찾아보기]로 고르세요.');
    Exit;
  end;
  AppDir := ExpandFileName(AppDir);
  WizardForm.DirEdit.Text := AppDir;
  if not FolderAllowed then
    Exit;
  if not CleanInterrupted then begin
    Tell('지난번 설치를 정리하지 못했습니다', '설치 폴더의 파일을 쓰고 있는 프로그램을 닫거나 Windows를 다시 시작한 뒤 다시 실행하세요.'#13#10#13#10 + AppDir);
    Exit;
  end;
  if not SpaceEnough or not EnsureRuntime then
    Exit;
  WaitPage.SetText('{#AppName}이 닫히기를 기다리고 있습니다.', '');
  Result := EnsureClosed('설치하려면 {#AppName}을 닫아야 합니다. 설정과 색인은 그대로 남습니다.', WizardSilent);
end;

// ---------------------------------------------------------------- 설치 진행

procedure SwapFailed(const Text: String);
begin
  Tell('새 버전으로 바꾸지 못했습니다', Text);
  Abort;
end;

procedure SwapIn;
var
  NewPaths, NewSizes, OldPaths, OldSizes, Units: TStringList;
  Version: String;
  Size: Int64;
  I: Integer;
begin
  // 푸는 동안 앱을 켰을 수 있다.
  if not EnsureClosed('설치를 마치려면 {#AppName}을 닫아야 합니다. 설정과 색인은 그대로 남습니다.', WizardSilent) then
    Abort;
  NewPaths := TStringList.Create;
  NewSizes := TStringList.Create;
  OldPaths := TStringList.Create;
  OldSizes := TStringList.Create;
  Units := TStringList.Create;
  try
    if not ReadList(Staging('new\{#ListFile}'), NewPaths, NewSizes, Version) then
      SwapFailed('설치 파일이 손상되었습니다. 다시 받아 실행하세요.');
    for I := 0 to NewPaths.Count - 1 do
      if not FileSize64(Staging('new\' + NewPaths[I]), Size) or (IntToStr(Size) <> NewSizes[I]) then
        SwapFailed('방금 푼 파일이 없어졌거나 바뀌었습니다. 백신 프로그램이 막았는지 확인하세요.'#13#10#13#10 + NewPaths[I]);
    ReadList(AppDir + '\{#ListFile}', OldPaths, OldSizes, Version);
    AddUnits(Units, NewPaths);
    AddUnits(Units, OldPaths);
    // 목록은 맨 나중에 바꾼다. .setup\new에 목록이 남아 있으면 바꾸던 중에 끊긴 것이다.
    Units.Add('{#ListFile}');
    ForceDirectories(Staging('old'));
    for I := 0 to Units.Count - 1 do begin
      if Exists(AppDir + '\' + Units[I]) and not Move(AppDir + '\' + Units[I], Staging('old\' + Units[I])) then
        SwapFailed('다른 프로그램이 쓰고 있는 파일이 있습니다. 그 프로그램을 닫거나 Windows를 다시 시작한 뒤 다시 실행하세요.'#13#10#13#10 +
          AppDir + '\' + Units[I]);
      if Exists(Staging('new\' + Units[I])) and not Move(Staging('new\' + Units[I]), AppDir + '\' + Units[I]) then
        SwapFailed('파일을 옮기지 못했습니다. 백신 프로그램이 막았는지 확인하세요.'#13#10#13#10 + AppDir + '\' + Units[I]);
    end;
    Swapped := True;
  finally
    NewPaths.Free;
    NewSizes.Free;
    OldPaths.Free;
    OldSizes.Free;
    Units.Free;
  end;
end;

// [Icons]에서 부른다. 이때 난 Abort는 Inno가 설치 전체를 되돌리는 신호로 받는다.
function NewVersionExe(Param: String): String;
begin
  if not Swapped then
    SwapIn;
  Result := AppDir + '\{#AppExe}';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then begin
    AppDirExisted := DirExists(AppDir);
    Started := True;
  end else if CurStep = ssPostInstall then begin
    Done := True;
    RemoveOldVersion;
  end;
end;

procedure DeinitializeSetup;
var
  Link: String;
begin
  if not Started or Done then
    Exit;
  // 취소했거나 실패했다. Inno가 되돌린 뒤에 불린다.
  if not RollBack then
    Tell('바꾼 것을 다 되돌리지 못했습니다', '설치 폴더의 파일을 쓰고 있는 프로그램이 있습니다. Windows를 다시 시작한 뒤 이 설치 파일을 다시 실행하면 이어서 정리합니다.');
  if Updating then begin
    // 되돌리면서 Inno가 지운 바로 가기를 다시 만든다.
    try
      Link := ExpandConstant('{userprograms}\{#AppName}.lnk');
      if HadStartMenu and not FileExists(Link) then
        CreateShellLink(Link, '', AppDir + '\{#AppExe}', '', AppDir, '', 0, SW_SHOWNORMAL);
      Link := ExpandConstant('{userdesktop}\{#AppName}.lnk');
      if HadDesktop and not FileExists(Link) then
        CreateShellLink(Link, '', AppDir + '\{#AppExe}', '', AppDir, '', 0, SW_SHOWNORMAL);
    except
      Log('바로 가기를 다시 만들지 못함: ' + GetExceptionMessage);
    end;
  end else begin
    RemoveDir(AppDir + '\uninstall');
    if not AppDirExisted then
      RemoveDir(AppDir);
  end;
end;

// ---------------------------------------------------------------- 제거

var
  RemoveData: Boolean;

function InitializeUninstall: Boolean;
var
  Paths, Sizes: TStringList;
  Version: String;
begin
  Result := False;
  AppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if CheckForMutexes('{#AppName}Setup') then begin
    Tell('{#AppName} 설치 창이 열려 있습니다', '설치를 마치거나 닫은 뒤 다시 제거하세요.');
    Exit;
  end;
  Paths := TStringList.Create;
  Sizes := TStringList.Create;
  try
    Result := ReadList(AppDir + '\{#ListFile}', Paths, Sizes, Version);
  finally
    Paths.Free;
    Sizes.Free;
  end;
  if not Result then
    Tell('설치한 파일의 목록이 없습니다', '무엇을 지워야 하는지 알 수 없어 멈췄습니다. 설치 파일을 다시 실행해 덮어 설치한 뒤 제거하세요.');
end;

function FolderBytes(const Folder: String): Int64;
var
  Find: TFindRec;
begin
  Result := 0;
  if FindFirst(Folder + '\*', Find) then
    try
      repeat
        if (Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
          Result := Result + Int64(Find.SizeHigh) * 4294967296 + Find.SizeLow;
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

procedure AskAboutData;
var
  Size: Int64;
  Text: String;
begin
  RemoveData := HasSwitch('/REMOVEDATA');
  if RemoveData or UninstallSilent or not DirExists(DataDir) then
    Exit;
  Size := FolderBytes(DataDir);
  if Size < 1048576 then
    Text := '1MB 미만'
  else if Size < 1073741824 then
    Text := IntToStr(Size div 1048576) + 'MB'
  else
    Text := Gigabytes(Size, True);
  case SuppressibleTaskDialogMsgBox('설정과 색인을 남길까요?',
      '남겨 두면 다시 설치했을 때 이어서 씁니다. 지우면 검색할 폴더를 다시 고르고 색인도 처음부터 만들어야 합니다.'#13#10#13#10 +
      DataDir + ' (' + Text + ')', mbInformation, MB_YESNOCANCEL, ['남기기', '지우기', '취소'], 0, IDYES) of
    IDYES: RemoveData := False;
    IDNO: RemoveData := True;
  else
    Abort;
  end;
end;

// 앱이 등록한 로그인 시 실행 항목. 다른 폴더의 NoseOut이나 다른 프로그램이 만든 항목은 두고 나온다.
procedure RemoveStartup;
var
  Value: String;
begin
  if RegQueryStringValue(HKCU, RunKey, '{#AppName}', Value) and
     (CompareText(Trim(Value), '"' + AppDir + '\{#AppExe}" --startup') = 0) then begin
    RegDeleteValue(HKCU, RunKey, '{#AppName}');
    RegDeleteValue(HKCU, ApprovedKey, '{#AppName}');
  end;
end;

// Folder에서 이름이 맞는 파일만 지우고, 비었으면 폴더도 지운다. 이름은 |로 나눠 적는다.
procedure DeleteOnly(const Folder, Names: String);
var
  Rest: String;
  P, Tries: Integer;
begin
  Rest := Names + '|';
  while Rest <> '' do begin
    P := Pos('|', Rest);
    for Tries := 1 to 8 do begin
      if DelTree(Folder + '\' + Copy(Rest, 1, P - 1), False, True, False) then
        Break;
      Sleep(250);
    end;
    Rest := Copy(Rest, P + 1, Length(Rest));
  end;
  RemoveDir(Folder);
end;

// Folder 바로 아래에서 이름이 Pattern과 맞는 폴더만 고른다.
procedure ListFolders(const Folder, Pattern: String; const Names: TStringList);
var
  Find: TFindRec;
begin
  Names.Clear;
  if FindFirst(Folder + '\' + Pattern, Find) then
    try
      repeat
        // 다른 곳을 가리키는 폴더(junction)는 고르지 않는다.
        if ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and (Find.Name <> '.') and (Find.Name <> '..') and
           not IsLink(Folder + '\' + Find.Name) then
          Names.Add(Folder + '\' + Find.Name);
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

// 설치한 뒤 "FFmpeg 다운로드.ps1"과 "받아쓰기 다운로드.ps1"로 받은 것. 배포본에 들어 있는 이름만 지운다.
procedure RemoveDownloads;
var
  Folders, Licenses: TStringList;
  I, K: Integer;
begin
  Folders := TStringList.Create;
  Licenses := TStringList.Create;
  try
    ListFolders(AppDir + '\vendor\ffmpeg', 'ffmpeg-*', Folders);
    for I := 0 to Folders.Count - 1 do begin
      DeleteOnly(Folders[I] + '\bin', 'ffmpeg.exe|ffprobe.exe|ffplay.exe');
      DeleteOnly(Folders[I] + '\doc', '*.html|*.css');
      DeleteOnly(Folders[I] + '\presets', '*.ffpreset');
      DeleteOnly(Folders[I], 'LICENSE.txt');
    end;
    ListFolders(AppDir + '\vendor\transcribe', 'transcribe-*', Folders);
    for I := 0 to Folders.Count - 1 do begin
      ListFolders(Folders[I] + '\licenses\src\third_party', '*', Licenses);
      for K := 0 to Licenses.Count - 1 do
        DeleteOnly(Licenses[K], 'LICENSE');
      RemoveDir(Folders[I] + '\licenses\src\third_party');
      RemoveDir(Folders[I] + '\licenses\src');
      DeleteOnly(Folders[I] + '\licenses\ggml', 'LICENSE');
      DeleteOnly(Folders[I] + '\licenses', 'LICENSE');
      DeleteOnly(Folders[I], 'ggml.dll|ggml-*.dll|transcribe.dll');
    end;
    DeleteOnly(AppDir + '\models', 'koasr-nano-*.gguf');
    // 받다가 끊긴 임시 폴더
    ListFolders(AppDir, '.ffmpeg-download-*', Folders);
    for I := 0 to Folders.Count - 1 do
      DelTree(Folders[I], True, True, True);
    ListFolders(AppDir, '.transcribe-download-*', Folders);
    for I := 0 to Folders.Count - 1 do
      DelTree(Folders[I], True, True, True);
  finally
    Folders.Free;
    Licenses.Free;
  end;
  RemoveDir(AppDir + '\vendor\ffmpeg');
  RemoveDir(AppDir + '\vendor\transcribe');
  RemoveDir(AppDir + '\vendor');
end;

// 앱이 설정 폴더에 만드는 이름만 지운다. 이 목록이 src와 맞는지는 tests/test_installer.py가 확인한다.
const
  DataFiles = 'settings.json|settings.json.*.tmp|settings.json.bad*|index.sqlite|index.sqlite-*|index.sqlite.reading|' +
    'code.sqlite|code.sqlite-*|code.sqlite.reading|names.sqlite|names.sqlite-*|app.log|app.log.1|app.log.2|app.lock|' +
    'startup-error.log|migrated-from-DigUpWin.json';
  WorkFiles = 'noseout-working|????????????????????????????????.wav|frame-*.jpg|page-*.png|control.png|control.wav';

procedure RemoveSettings;
var
  Folders: TStringList;
  Kinds: TArrayOfString;
  I, K: Integer;
begin
  Folders := TStringList.Create;
  try
    // 소리·장면·PDF를 읽을 때 만드는 임시 폴더(noseout-audio-xxxxxxxx 등)
    Kinds := ['audio', 'video', 'pdf', 'check'];
    for K := 0 to GetArrayLength(Kinds) - 1 do begin
      ListFolders(DataDir, 'noseout-' + Kinds[K] + '-????????', Folders);
      for I := 0 to Folders.Count - 1 do
        DeleteOnly(Folders[I], WorkFiles);
    end;
  finally
    Folders.Free;
  end;
  DeleteOnly(DataDir + '\runtime', 'msvcp140-*.dll|msvcp140-*.dll.*.tmp');
  DeleteOnly(DataDir, DataFiles);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Paths, Sizes: TStringList;
  Version: String;
begin
  if CurUninstallStep = usAppMutexCheck then begin
    if not EnsureClosed('제거하려면 {#AppName}을 닫아야 합니다.', UninstallSilent) then
      Abort;
    AskAboutData;
  end else if CurUninstallStep = usUninstall then begin
    RemoveStartup;
    // 끊긴 설치가 남긴 것도 함께 지운다. 바꾸던 중이었다면 먼저 되돌려야 사용자 파일을 가려낼 수 있다.
    Updating := True;
    CleanInterrupted;
    Paths := TStringList.Create;
    Sizes := TStringList.Create;
    try
      if ReadList(AppDir + '\{#ListFile}', Paths, Sizes, Version) and not DeleteListed(AppDir, Paths) then
        Tell('지우지 못한 파일이 있습니다', '다른 프로그램이 쓰고 있는 파일이 남았습니다. Windows를 다시 시작한 뒤 이 폴더를 지우세요.'#13#10#13#10 + AppDir);
    finally
      Paths.Free;
      Sizes.Free;
    end;
    RemoveDownloads;
    if RemoveData then
      RemoveSettings;
  end;
end;

#ifdef Testing
// 테스트용 설치 파일에만 있다. /TESTSIGNATURE=파일이면 서명 확인 결과만 적고 끝낸다.
function InitializeSetup: Boolean;
var
  Target, Answer: String;
begin
  Target := ExpandConstant('{param:testsignature|}');
  Result := Target = '';
  if not Result then begin
    Answer := 'rejected';
    if RuntimeFileTrusted(Target) then
      Answer := 'trusted';
    SaveStringToFile(ExpandConstant('{param:testanswer|}'), Answer, False);
  end;
end;
#endif
