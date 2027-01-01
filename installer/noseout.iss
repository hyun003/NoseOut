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
; 예전 이름의 설정 폴더(src/noseout/paths.py의 LEGACY_DIR)
#ifndef OldName
  #define OldName "DigUpWin"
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
; 지금 받는 파일의 제품 이름. 권한을 묻는 창과 Windows의 앱 목록에도 이 이름이 나온다(뒤에 버전이 붙는다).
#define RuntimeName "Microsoft Visual C++ v14 Redistributable (x64)"
#define ListFile "installed-files.txt"
; 설치를 시작할 때 .setup에 가장 먼저 만드는 표식. 이것이 있고 내용도 같아야 끊긴 설치로 보고 정리한다.
#define MarkFile "noseout-setup"
; 앱이 처음 켜질 때 만드는 런타임 사본(runtime_setup.py)이 있는 폴더
#define RuntimeFolder "_internal\numpy.libs"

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
SelectDirDesc=[name/ver] 버전을 지금 로그인한 계정에 설치합니다.
SelectDirLabel3=그대로 두고 [설치]를 누르면 됩니다.
WizardReady=업데이트
ReadyLabel1=
ReadyLabel2a=
ReadyLabel2b=
WizardPreparing=설치 준비
PreparingDesc=설치할 준비를 하고 있습니다.
WizardInstalling=설치 중
InstallingLabel=끝날 때까지 기다려 주세요.
StatusExtractFiles=파일을 푸는 중...
StatusCreateIcons=새 파일을 제자리에 넣는 중...
StatusRollback=바꾼 것을 되돌리는 중...
SetupAborted=설치를 마치지 못했습니다.%n%n바꾼 것은 되돌렸습니다.
FinishedHeadingLabel=설치를 마쳤습니다
FinishedLabelNoIcons=시작 메뉴에서 [name]을 열 수 있습니다.%n제거는 Windows 설정의 [앱 > 설치된 앱]에서 합니다.
FinishedLabel=시작 메뉴에서 [name]을 열 수 있습니다.%n제거는 Windows 설정의 [앱 > 설치된 앱]에서 합니다.
ClickFinish=
ConfirmUninstall=%1을 제거할까요?%n%n검색하던 내 파일은 그대로 남습니다.
UninstallStatusLabel=%1을 제거하고 있습니다.
; 남은 파일이 있으면 [Code]의 TellLeft가 그때만 알린다.
UninstalledAll=%1을 제거했습니다.
UninstalledMost=%1을 제거했습니다.%n%n다른 프로그램이 쓰고 있어 지우지 못한 것이 있습니다.
StatusUninstalling=%1을 제거하는 중...

[Dirs]
; 폴더는 [Code]의 RemoveEmpty가 지운다. Inno는 다른 곳을 가리키는 폴더(junction)의 연결을 안에 파일이 있어도 지운다.
Name: "{app}"; Flags: uninsneveruninstall
Name: "{app}\uninstall"; Flags: uninsneveruninstall
Name: "{app}\.setup"; Attribs: hidden; Flags: uninsneveruninstall

[Files]
; 폴더를 훑어 담지 않는다. FilesSource에는 build_installer.py가 확인한 목록대로 파일마다 한 줄씩 경로와 SHA-256이 적혀 있다.
; 그래서 목록에 없는 것은 담기지 않고, 담으면서 읽은 내용이 목록과 다르면 만들기를 멈춘다.
; 자리를 옮기는 파일이라 Inno의 제거 기록에 넣지 않는다. 제거는 installed-files.txt를 보고 [Code]에서 한다.
; touch는 모든 파일의 고친 시각을 목록 파일과 같게 맞춘다. 그래서 그대로인 파일을 해시를 계산하지 않고 알아본다(IsIntact).
; Check가 있는 항목은 Inno가 필요한 공간으로 세지 않는다. 그래서 "그래도 계속할까요?"라는 Inno의 창이 뜨지 않고 SpaceEnough만 확인한다.
#define PackFlags "Flags: ignoreversion touch uninsneveruninstall; Check: Always"
#include FilesSource
Source: "{#ListSource}"; DestDir: "{app}\.setup\new"; DestName: "{#ListFile}"; {#PackFlags}

[Icons]
; 표: 바로 가기와 앱 목록의 등록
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

  WM_CLOSE = $10;
  WM_QUERYENDSESSION = $11;
  WM_ENDSESSION = $16;
  ENDSESSION_CLOSEAPP = 1;
  SMTO_ABORTIFHUNG = 2;
  ERROR_SHARING_VIOLATION = 32;
  ERROR_CANCELLED = 1223;
  MarkText = '{#AppName} setup is working in this folder and removes it when it is done.'#13#10;

#ifdef Testing
  #define WaitSeconds 3
  CloseSeconds = 4;
#else
  #define WaitSeconds 15
  CloseSeconds = 20;
#endif
  RetrySeconds = {#WaitSeconds};       // 다른 프로그램이 잠깐 붙든 파일을 기다리는 시간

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
  Holding: THandle;           // 앱을 켜지 못하게 혼자 열어 둔 실행 파일(HoldApp). 없으면 0
  Waiting: Boolean;           // 기다리는 까닭을 보이는 중인가(Wait)
  StatusBefore: String;       // 그 전에 보이던 글
  Gathered: Boolean;          // 제자리에 둘 수 없어 '이전 파일'에 모은 것이 있는가
  Judged: TStringList;        // 내용을 확인한 실행 중인 파일과 그 결과(IsOurProgram)
  DesktopCheck: TNewCheckBox;
  FolderNote, UpdateText, UpdateNote: TNewStaticText;
  UpdateName, UpdateTitle, UpdateButton: String;     // 업데이트 화면의 제목, 설명, 단추
  Lower: Boolean;             // 지금 설치된 것보다 낮은 버전인가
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
function GetText(Target: String; Source: INT_PTR; Count: Integer): INT_PTR;
external 'lstrcpynW@kernel32.dll stdcall';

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
function GetWindowLong(Wnd: HWND; Index: Integer): LongInt;
external 'GetWindowLongW@user32.dll stdcall';
function SendMessageTimeout(Wnd: HWND; Msg: UINT; W: WPARAM; L: LPARAM; Flags, Timeout: UINT; var Reply: DWORD_PTR): LRESULT;
external 'SendMessageTimeoutW@user32.dll stdcall';
function CreateFile(Name: String; Access, Share: DWORD; Security: INT_PTR; Creation, Flags: DWORD; Template: THandle): THandle;
external 'CreateFileW@kernel32.dll stdcall';
function PeekMessage(Msg: INT_PTR; Wnd: HWND; First, Last, Remove: UINT): BOOL;
external 'PeekMessageW@user32.dll stdcall';
function TranslateMessage(Msg: INT_PTR): BOOL;
external 'TranslateMessage@user32.dll stdcall';
function DispatchMessage(Msg: INT_PTR): LRESULT;
external 'DispatchMessageW@user32.dll stdcall';
function GetFileAttributes(Name: String): DWORD;
external 'GetFileAttributesW@kernel32.dll stdcall';
function SetFileAttributes(Name: String; Attributes: DWORD): BOOL;
external 'SetFileAttributesW@kernel32.dll stdcall';
function GetFileInformationByHandleEx(Handle: THandle; Kind: Integer; Info: INT_PTR; Size: DWORD): BOOL;
external 'GetFileInformationByHandleEx@kernel32.dll stdcall';
function GetFinalPathNameByHandle(Handle: THandle; Name: String; Size, Flags: DWORD): DWORD;
external 'GetFinalPathNameByHandleW@kernel32.dll stdcall';

function GetFileVersionInfoSize(FileName: String; var Ignored: DWORD): DWORD;
external 'GetFileVersionInfoSizeW@version.dll stdcall delayload';
function GetFileVersionInfo(FileName: String; Ignored, Size: DWORD; Info: INT_PTR): BOOL;
external 'GetFileVersionInfoW@version.dll stdcall delayload';
function VerQueryValue(Info: INT_PTR; Name: String; var Value: INT_PTR; var Size: UINT): BOOL;
external 'VerQueryValueW@version.dll stdcall delayload';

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

// 테스트용 설치 파일에만 있다. /TESTKILLCOPY=1이면 파일을 절반쯤 풀었을 때 강제 종료한다.
procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if (ExpandConstant('{param:testkillcopy|0}') = '1') and (CurProgress > MaxProgress div 2) then
    TerminateProcess(GetCurrentProcess, 99);
end;
#endif

// 테스트용 설치 파일에서 /TESTKILLAT=이름이면 그 자리에서 스스로 강제 종료한다. 실제 설치 파일에서는 아무 일도 하지 않는다.
procedure TestPoint(const Name: String);
begin
#ifdef Testing
  if Name = ExpandConstant('{param:testkillat|}') then
    TerminateProcess(GetCurrentProcess, 99);
#endif
end;

// ---------------------------------------------------------------- 공통

function Always: Boolean;
begin
  Result := True;
end;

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

// 다른 곳을 가리키는 폴더(junction)나 링크인가. OneDrive의 자리표시자도 재분석 지점이지만 다른 곳을 가리키지는 않는다.
function IsLink(const Path: String): Boolean;
var
  Attributes, Tag: DWORD;
  Handle: THandle;
  Info: INT_PTR;
begin
  Attributes := GetFileAttributes(Path);
  Result := (Attributes <> $FFFFFFFF) and ((Attributes and $400) <> 0);
  if not Result then
    Exit;
  Handle := CreateFile(Path, 0, 7, 0, 3, $02200000, 0);     // OPEN_EXISTING, 폴더와 링크 자체를 연다
  if Handle = THandle(-1) then
    Exit;
  Info := LocalAlloc($40, 8);
  if GetFileInformationByHandleEx(Handle, 9, Info, 8) then begin     // FILE_ATTRIBUTE_TAG_INFO: 속성, 종류
    GetDWORD(Tag, Info + 4, 4);
    Result := (Tag and $20000000) <> 0;                     // 이름을 대신하는 종류(junction, 심볼릭 링크)
  end;
  LocalFree(Info);
  CloseHandle(Handle);
end;

// 찾은 것이 그 안을 들여다봐도 되는 폴더인가
function IsFolder(const Find: TFindRec; const Path: String): Boolean;
begin
  Result := ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and (((Find.Attributes and $400) = 0) or not IsLink(Path));
end;

procedure MakeWritable(const Path: String);
var
  Attributes: DWORD;
begin
  Attributes := GetFileAttributes(Path);
  if (Attributes <> $FFFFFFFF) and ((Attributes and FILE_ATTRIBUTE_READONLY) <> 0) then
    SetFileAttributes(Path, Attributes and not FILE_ATTRIBUTE_READONLY);
end;

function Staging(const Path: String): String;
begin
  Result := AppDir + '\.setup\' + Path;
end;

function DataDir: String;
begin
  Result := ExpandConstant('{localappdata}\{#AppName}');
end;

// 예전 이름으로 쓰던 설정 폴더. 설정 폴더가 없을 때 앱이 여기서 옮겨 온다(paths.py).
function OldDataDir: String;
begin
  Result := ExpandConstant('{localappdata}\{#OldName}');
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

// ---------------------------------------------------------------- 기다리기

// 창이 멈추지 않게 창으로 온 메시지를 처리하며 쉰다.
procedure Breathe(const Milliseconds: Integer);
var
  Msg: INT_PTR;
  I: Integer;
begin
  Msg := LocalAlloc($40, 64);
  for I := 0 to Milliseconds div 50 do begin
    while PeekMessage(Msg, 0, 0, 0, 1) do begin
      TranslateMessage(Msg);
      DispatchMessage(Msg);
    end;
    if I > 0 then
      Sleep(50);
  end;
  LocalFree(Msg);
end;

// 지금 보이는 진행 화면에 무엇을 기다리는지 적는다.
procedure ShowStatus(const Text, FileName: String; const Endless: Boolean);
var
  Gauge: TNewProgressBar;
  Line: TNewStaticText;
begin
  if IsUninstaller then begin
    Gauge := UninstallProgressForm.ProgressBar;
    Line := UninstallProgressForm.StatusLabel;
  end else if WizardForm.CurPageID = WaitPage.ID then begin
    Gauge := WaitPage.ProgressBar;            // 늘 움직이는 막대다
    Line := WaitPage.Msg1Label;
    WaitPage.Msg2Label.Caption := FileName;
  end else begin
    Gauge := WizardForm.ProgressGauge;
    Line := WizardForm.StatusLabel;
    WizardForm.FilenameLabel.Caption := FileName;
    WizardForm.FilenameLabel.Visible := Endless;
  end;
  StatusBefore := Line.Caption;
  Line.Caption := Text;
  if Endless then
    Gauge.Style := npbstMarquee
  else if IsUninstaller or (WizardForm.CurPageID <> WaitPage.ID) then
    Gauge.Style := npbstNormal;
end;

// 다른 프로그램이 붙들고 있는 파일을 다시 해 보기 전에 쉰다. 백신은 대개 1초 안에 놓으므로 그보다 길어질 때만 까닭을 보인다.
procedure Wait(const Tries: Integer; const FileName: String);
begin
  if (Tries = 4) and not Waiting then begin
    Log('다른 프로그램이 쓰고 있어 기다림: ' + FileName);
    try
      ShowStatus('다른 프로그램이 쓰고 있는 파일을 기다리는 중... (한 파일에 {#WaitSeconds}초까지)', FileName, True);
      Waiting := True;
    except
      // 화면이 아직 없거나 이미 닫혔다
    end;
  end;
  Breathe(250);
end;

procedure WaitOver;
begin
  if Waiting then
    ShowStatus(StatusBefore, '', False);
  Waiting := False;
end;

// ---------------------------------------------------------------- 설치한 파일의 목록

// 파일을 마지막으로 고친 시각. 글자로 바꿔 같은지만 비교한다.
function Stamp(const FileName: String): String;
var
  Find: TFindRec;
begin
  Result := '';
  if FindFirst(FileName, Find) then begin
    Result := IntToStr(Find.LastWriteTime.dwHighDateTime) + '.' + IntToStr(Find.LastWriteTime.dwLowDateTime);
    FindClose(Find);
  end;
end;

// 한 줄은 "크기|SHA-256|설치 폴더에서의 경로"다.
function AddFile(const Line: String; const Paths, Sums: TStringList): Boolean;
var
  P: Integer;
  Path: String;
begin
  P := Pos('|', Line) + 65;
  Path := Copy(Line, P + 1, Length(Line));
  Result := (P > 66) and (Copy(Line, P, 1) = '|') and (Path <> '') and (Path[1] <> '\') and (Pos(':', Path) = 0) and
    (Pos('/', Path) = 0) and (Pos('\..\', '\' + Path + '\') = 0);
  if Result then begin
    Sums.Add(Copy(Line, 1, P - 1));
    Paths.Add(Path);
  end else
    Log('잘못된 목록: ' + Line);
end;

// 설치한 파일의 목록. 첫 줄은 "NoseOut|버전|나머지 줄의 SHA-256"이다. 한 글자라도 없어지거나 바뀌었으면 목록이 없는 것으로 본다.
function ReadList(const FileName: String; const Paths, Sums: TStringList; var Version: String): Boolean;
var
  Lines: TArrayOfString;
  Body, Installed: String;
  I, Tries: Integer;
begin
  Result := False;
  Version := '';
  Paths.Clear;
  Sums.Clear;
  // 백신 등이 잠깐 붙들고 있으면 기다린다. 목록이 없는 것으로 잘못 보면 안 된다.
  Tries := 1;
  while not LoadStringsFromFile(FileName, Lines) do begin
    if not FileExists(FileName) or (Tries > RetrySeconds * 4) then begin
      WaitOver;
      Exit;
    end;
    Wait(Tries, FileName);
    Tries := Tries + 1;
  end;
  WaitOver;
  if GetArrayLength(Lines) < 2 then
    Exit;
  for I := 1 to GetArrayLength(Lines) - 1 do
    Body := Body + Lines[I] + #10;
  Version := Copy(Lines[0], Length('{#AppName}|') + 1, Length(Lines[0]) - Length('{#AppName}|') - 65);
  Result := Lines[0] = '{#AppName}|' + Version + '|' + GetSHA256OfUnicodeString(Body);
  for I := 1 to GetArrayLength(Lines) - 1 do
    Result := Result and AddFile(Lines[I], Paths, Sums);
  Installed := '|' + Stamp(FileName);
  for I := 0 to Sums.Count - 1 do
    Sums[I] := Sums[I] + Installed;
  if not Result then begin
    Log('목록이 온전하지 않음: ' + FileName);
    Version := '';
    Paths.Clear;
    Sums.Clear;
  end;
end;

// 설치한 뒤 앱의 설정에서 받는 파일. PartsSource는 build_installer.py가 src\noseout\assets\parts.json으로 만든다.
procedure ReadParts(const Paths, Sums: TStringList);
begin
  Paths.Clear;
  Sums.Clear;
#define PartsFile FileOpen(PartsSource)
#define Part
#sub AddPart
  #define Part Trim(FileRead(PartsFile))
  #if Part != ""
  AddFile('{#Part}', Paths, Sums);
  #endif
#endsub
#for {0; !FileEof(PartsFile); 0} AddPart
#expr FileClose(PartsFile)
end;

// 파일이 설치한(받은) 그대로인가. Sum은 "크기|SHA-256"이고, 설치한 파일이면 뒤에 "|목록 파일의 고친 시각"이 붙는다.
// 크기와 고친 시각이 그대로면 바뀌지 않은 것이다. 시각이 다르면 내용을 확인한다. 끝내 읽지 못하면 Unread가 True다.
function IsIntact(const FileName, Sum: String; var Unread: Boolean): Boolean;
var
  Size: Int64;
  Digest: String;
  Tries: Integer;
begin
  Result := False;
  Unread := False;
  if not FileSize64(FileName, Size) or (Pos(IntToStr(Size) + '|', Sum) <> 1) then
    Exit;
  Digest := Copy(Sum, Length(IntToStr(Size)) + 2, Length(Sum));
  Result := Copy(Digest, 65, Length(Digest)) = '|' + Stamp(FileName);
  if Result then
    Exit;
  Breathe(0);
  for Tries := 1 to RetrySeconds * 4 do begin
    Unread := False;
    try
      Result := GetSHA256OfFile(FileName) = Copy(Digest, 1, 64);
    except
      Unread := True;
      Log('읽지 못함: ' + GetExceptionMessage);
    end;
    if not Unread then           // Pascal Script에서는 try 안의 Break가 듣지 않는다
      Break;
    Wait(Tries, FileName);
  end;
  WaitOver;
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

// 앱의 실행 파일을 맨 앞이나 맨 뒤로 보낸다. 꺼낼 때는 먼저, 넣을 때는 나중에 옮겨야 반쯤 바뀐 폴더에서 앱이 켜지지 않는다.
procedure PutAppExe(const Units: TStringList; const First: Boolean);
var
  I: Integer;
begin
  I := Units.IndexOf('{#AppExe}');
  if I < 0 then
    Exit;
  Units.Delete(I);
  if First then
    Units.Insert(0, '{#AppExe}')
  else
    Units.Add('{#AppExe}');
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

procedure LetGo;
begin
  if Holding <> 0 then
    CloseHandle(Holding);
  Holding := 0;
end;

// 실행 파일을 혼자 열어 둔다. 그동안 그 파일로 앱을 켤 수 없다(Windows가 다른 프로그램이 쓰고 있다고 알린다). 이름을 바꿔 옮기는 것은 된다.
// 이미 켜진 앱이 있어도 열리므로, 켜졌는지는 연 뒤에 확인한다(CloseAndHold).
procedure Hold(const FileName: String);
var
  Handle: THandle;
  Error, I: Integer;
begin
  LetGo;
  for I := 1 to RetrySeconds * 4 do begin
    Handle := CreateFile(FileName, $80000000, 4, 0, 3, 0, 0);     // 읽기, 지우기와 이름 바꾸기만 공유, OPEN_EXISTING
    Error := DLLGetLastError;
    if Handle <> THandle(-1) then
      Holding := Handle;
    if (Handle <> THandle(-1)) or (Error <> ERROR_SHARING_VIOLATION) then
      Break;
    Wait(I, FileName);
  end;
  WaitOver;
  if (Holding = 0) and FileExists(FileName) then
    Log('실행 파일을 잡아 두지 못함: ' + FileName);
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
    Wait(I, Source);
  end;
  WaitOver;
  if not Result then
    Log('옮기지 못함: ' + Source + ' -> ' + Target);
#ifdef Testing
  TestMoves := TestMoves + 1;
  TestPoint('move' + IntToStr(TestMoves));
#endif
end;

// ---------------------------------------------------------------- 파일 지우기

// 지우는 함수는 여기에만 둔다. 이 함수들을 부르는 줄에는 '표: 이름'을 적는다. 이름은 docs/installer.md의 지우는 자리 표에 있는 것과 같아야 한다.

// 빈 폴더만 지운다. 다른 곳을 가리키는 폴더는 안에 파일이 있어도 지워지므로 거른다. 읽기 전용 표시가 있어도 지우고, 못 지우면 되돌려 놓는다.
function RemoveEmpty(const Folder: String): Boolean;
var
  Attributes: DWORD;
begin
  Attributes := GetFileAttributes(Folder);
  Result := (Attributes <> $FFFFFFFF) and not IsLink(Folder);
  if not Result then
    Exit;
  MakeWritable(Folder);
  Result := RemoveDir(Folder);     // 표: 빈 폴더
  if not Result and ((Attributes and FILE_ATTRIBUTE_READONLY) <> 0) then
    SetFileAttributes(Folder, Attributes);
end;

// 이름이 틀과 꼭 맞는가. 틀에서 <h32>는 16진수 32자, <r8>은 a-z0-9_ 8자, <u10>은 A-Z0-9 10자, <d6>은 숫자 6자 이상이다.
// Windows의 *와 ?는 짧은 이름(8.3)이나 없는 글자와도 맞으므로 지울 파일을 고르는 데 쓰지 않는다.
function Fits(const Name, Shape: String): Boolean;
var
  I, K, Last, Least, Count: Integer;
  Kind, Allowed: String;
begin
  Result := False;
  I := 1;
  K := 1;
  while K <= Length(Shape) do begin
    if Copy(Shape, K, 1) <> '<' then begin
      if (I > Length(Name)) or (CompareText(Copy(Name, I, 1), Copy(Shape, K, 1)) <> 0) then
        Exit;
      I := I + 1;
      K := K + 1;
      Continue;
    end;
    Last := K + Pos('>', Copy(Shape, K, 10)) - 1;
    Kind := Copy(Shape, K + 1, 1);
    Least := StrToInt(Copy(Shape, K + 2, Last - K - 2));
    if Kind = 'd' then
      Allowed := '0123456789'
    else if Kind = 'h' then
      Allowed := '0123456789abcdef'
    else if Kind = 'r' then
      Allowed := '0123456789abcdefghijklmnopqrstuvwxyz_'
    else
      Allowed := '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    Count := 0;
    while (I <= Length(Name)) and ((Count < Least) or (Kind = 'd')) and (Pos(Copy(Name, I, 1), Allowed) > 0) do begin
      I := I + 1;
      Count := Count + 1;
    end;
    if Count < Least then
      Exit;
    K := Last + 1;
  end;
  Result := I > Length(Name);
end;

// Shapes에는 틀을 |로 나눠 적는다.
function FitsAny(const Name, Shapes: String): Boolean;
var
  List: TArrayOfString;
  I: Integer;
begin
  Result := False;
  List := StringSplit(Shapes, ['|'], stExcludeEmpty);
  for I := 0 to GetArrayLength(List) - 1 do
    if Fits(Name, List[I]) then
      Result := True;
end;

// Folder에 이름이 틀과 맞는 파일만 있는가. 폴더, 링크, 모르는 이름이 하나라도 있으면 아니다. 비어 있으면 맞다.
function OnlyHas(const Folder, Shapes: String): Boolean;
var
  Find: TFindRec;
begin
  Result := True;
  if FindFirst(Folder + '\*', Find) then
    try
      repeat
        if (Find.Name <> '.') and (Find.Name <> '..') and
           (((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) or IsLink(Folder + '\' + Find.Name) or not FitsAny(Find.Name, Shapes)) then
          Result := False;
      until not Result or not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

// Root 바로 아래에서 이름이 틀과 맞는 폴더. 다른 곳을 가리키는 폴더는 고르지 않는다.
procedure ListFolders(const Root, Shapes: String; const Names: TStringList);
var
  Find: TFindRec;
begin
  Names.Clear;
  if FindFirst(Root + '\*', Find) then
    try
      repeat
        if FitsAny(Find.Name, Shapes) and IsFolder(Find, Root + '\' + Find.Name) then
          Names.Add(Find.Name);
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

// Path 자신이나 Root에서 Path로 가는 길이 다른 곳을 가리키는가. 사용자가 이어 둔 것이므로 이름이 같아도 지우지 않는다.
function BehindLink(const Root, Path: String): Boolean;
var
  Part: String;
begin
  Result := False;
  Part := Path;
  while (Part <> '') and not Result do begin
    Result := IsLink(Root + '\' + Part);
    Part := ExtractFileDir(Part);
  end;
end;

// 읽기 전용이어도 지운다. 없는 파일과 링크 너머의 파일은 지울 것이 없으므로 성공으로 본다.
function DeleteOne(const Root, Path: String): Boolean;
begin
  Result := True;
  if FileExists(Root + '\' + Path) and not BehindLink(Root, Path) then
    Result := DelTree(Root + '\' + Path, False, True, False);
end;

// 파일이 있던 폴더를 아래에서부터 비어 있을 때만 지운다.
procedure RemoveEmptyParents(const Root, Path: String);
var
  Folder: String;
begin
  if BehindLink(Root, Path) then
    Exit;
  Folder := ExtractFileDir(Path);
  while Folder <> '' do begin
    if DirExists(Root + '\' + Folder) and not RemoveEmpty(Root + '\' + Folder) then
      Break;
    Folder := ExtractFileDir(Folder);
  end;
end;

// 방금 닫은 앱의 DLL은 백신이나 Windows가 잠깐 더 붙들고 있을 수 있어 조금 기다리며 다시 지운다.
function DeleteFiles(const Root: String; const Paths: TStringList): Boolean;
var
  Left: String;
  I, Tries: Integer;
begin
  for Tries := 1 to RetrySeconds * 4 do begin
    Result := True;
    for I := 0 to Paths.Count - 1 do
      if not DeleteOne(Root, Paths[I]) then begin
        Left := Root + '\' + Paths[I];
        if Result then
          Log('아직 지우지 못함: ' + Left);
        Result := False;
      end;
    if Result then
      Break;
    Wait(Tries, Left);
  end;
  WaitOver;
  for I := 0 to Paths.Count - 1 do
    RemoveEmptyParents(Root, Paths[I]);
end;

// Root\Folder에서 이름이 틀과 맞는 파일만 지우고, 비었으면 폴더도 지운다. Folder가 ''이면 Root에서 지운다.
function DeleteOnly(const Root, Folder, Shapes: String): Boolean;
var
  Find: TFindRec;
  Paths: TStringList;
  Prefix: String;
begin
  Paths := TStringList.Create;
  try
    if Folder <> '' then
      Prefix := Folder + '\';
    if FindFirst(Root + '\' + Prefix + '*', Find) then
      try
        repeat
          if ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0) and FitsAny(Find.Name, Shapes) then
            Paths.Add(Prefix + Find.Name);
        until not FindNext(Find);
      finally
        FindClose(Find);
      end;
    Result := DeleteFiles(Root, Paths);
  finally
    Paths.Free;
  end;
  if Folder = '' then
    RemoveEmpty(Root)
  else
    RemoveEmptyParents(Root, Prefix + '*');
end;

// 설치 프로그램이나 받기 스크립트가 만든 임시 폴더를 통째로 지운다. 안에 있는 링크는 링크만 지운다. 폴더 자리에 링크가 있으면 그대로 둔다.
function DeleteTree(const Folder: String): Boolean;
var
  Tries: Integer;
begin
  Result := False;
  if IsLink(Folder) then
    Exit;
  for Tries := 1 to RetrySeconds * 4 do begin
    DelTree(Folder, True, True, True);
    Result := not DirExists(Folder);
    if Result then
      Break;
    Wait(Tries, Folder);
  end;
  WaitOver;
end;

const
  PartsGo = '따로 받은 영상·녹음 부품과 받아쓰기 부품은 함께 지워집니다. 다시 설치해서 쓰려면 또 받아야 합니다.';
  RuntimeCopies = 'msvcp140-<h32>.dll|msvcp140-<h32>.dll.<d1>-<h8>.tmp';
  Uninstaller = 'unins<d3>.exe|unins<d3>.dat|unins<d3>.msg';

// 목록에 있고 내용도 그대로인 파일만 지운다. 내용이 바뀐 파일은 사용자의 것으로 보고 남긴다.
function DeleteIntact(const Root: String; const Paths, Sums: TStringList): Boolean;
var
  Mine: TStringList;
  Unread: Boolean;
  I: Integer;
begin
  Result := True;
  Mine := TStringList.Create;
  try
    for I := 0 to Paths.Count - 1 do
      if FileExists(Root + '\' + Paths[I]) and not BehindLink(Root, Paths[I]) then begin
        if IsIntact(Root + '\' + Paths[I], Sums[I], Unread) then
          Mine.Add(Paths[I]);
        Result := Result and not Unread;
      end;
    Result := DeleteFiles(Root, Mine) and Result;
  finally
    Mine.Free;
  end;
  for I := 0 to Paths.Count - 1 do
    RemoveEmptyParents(Root, Paths[I]);
end;

// ---------------------------------------------------------------- 새 버전으로 바꾸기와 되돌리기

// .setup에서 쓰는 폴더: new(방금 푼 새 버전), old(옛 버전), trash\1, trash\2...(지울 옛 파일)
function NewTrash: String;
var
  I: Integer;
begin
  I := 1;
  while Exists(Staging('trash\' + IntToStr(I))) do
    I := I + 1;
  Result := Staging('trash\' + IntToStr(I));
end;

function SameFile(const A, B: String): Boolean;
var
  SizeA, SizeB: Int64;
begin
  Result := False;
  try
    Result := FileExists(A) and FileExists(B) and FileSize64(A, SizeA) and FileSize64(B, SizeB) and (SizeA = SizeB) and
      (GetSHA256OfFile(A) = GetSHA256OfFile(B));
  except
    Log('비교하지 못함: ' + GetExceptionMessage);
  end;
end;

// 같은 이름이 있으면 뒤에 .이전, .이전2...를 붙인다.
function FreeName(const Path: String): String;
var
  Number: Integer;
begin
  Result := Path;
  Number := 1;
  while Exists(Result) do begin
    Result := Path + '.이전';
    if Number > 1 then
      Result := Result + IntToStr(Number);
    Number := Number + 1;
  end;
end;

function GatherFolder: String;
begin
  Result := AppDir + '\이전 파일';
end;

// 사용자의 파일을 Target에 돌려놓는다. 경로가 너무 길거나 폴더 자리에 파일이 생겨서 그럴 수 없으면 '이전 파일'에 모은다.
function GiveBack(const Source, Target: String): Boolean;
var
  Tries: Integer;
begin
  Result := False;
  for Tries := 1 to RetrySeconds * 4 do begin
    ForceDirectories(ExtractFileDir(Target));
    Result := RenameFile(Source, FreeName(Target));
    if not Result and (Tries > 3) and ForceDirectories(GatherFolder) then begin
      Result := RenameFile(Source, FreeName(GatherFolder + '\' + ExtractFileName(Source)));
      Gathered := Gathered or Result;
      RemoveEmpty(GatherFolder);
    end;
    if Result then
      Break;
    Wait(Tries, Source);
  end;
  WaitOver;
  if Result then
    Log('사용자 파일을 남김: ' + Target)
  else
    Log('사용자 파일을 옮기지 못함: ' + Source);
end;

procedure TellGathered;
begin
  if Gathered then
    Tell('전에 있던 파일을 따로 모아 두었습니다', '어디에 두어야 할지 알 수 없는 파일을 지우지 않고 아래 폴더로 옮겼습니다. ' +
      '필요 없으면 지우세요.'#13#10#13#10 + GatherFolder);
  Gathered := False;
end;

// .setup\new나 .setup\old(Stage)에 있는 것을 하나씩 본다. 설치한 그대로인 우리 파일은 Trash로 치우고(Trash가 없으면 그대로 두고),
// 나머지는 사용자가 넣거나 바꾸거나 연결한 것이므로 Home에 돌려놓는다. 이름이 겹치면 이름을 바꿔 남기고, 내용까지 같으면 하나만 둔다.
// 하나라도 옮기지 못하면 False를 돌려준다. 그때는 Stage를 지우면 안 된다.
function SortOut(const Stage, Folder, Home, Trash: String; const Paths, Sums: TStringList): Boolean;
var
  Find: TFindRec;
  Path: String;
  Unread: Boolean;
  I: Integer;
begin
  Result := True;
  if not FindFirst(Stage + Folder + '\*', Find) then
    Exit;
  try
    repeat
      if (Find.Name = '.') or (Find.Name = '..') then
        Continue;
      Path := Folder + '\' + Find.Name;
      if CompareText(Path, '\{#ListFile}') = 0 then
        Continue;
      if IsFolder(Find, Stage + Path) then begin
        Result := SortOut(Stage, Path, Home, Trash, Paths, Sums) and Result;
        RemoveEmpty(Stage + Path);
        Continue;
      end;
      I := Paths.IndexOf(Copy(Path, 2, Length(Path)));
      if IsLink(Stage + Path) then
        Result := GiveBack(Stage + Path, Home + Path) and Result
      else if ((I >= 0) and IsIntact(Stage + Path, Sums[I], Unread)) or
          ((CompareText(Folder, '\{#RuntimeFolder}') = 0) and FitsAny(Find.Name, RuntimeCopies)) then begin
        if Trash <> '' then
          Result := Move(Stage + Path, Trash + Path) and Result;
      end else if SameFile(Stage + Path, AppDir + Path) then
        Result := DeleteOne(Stage, Copy(Path, 2, Length(Path))) and Result     // 표: 이름이 겹친 사용자 파일
      else
        Result := GiveBack(Stage + Path, Home + Path) and Result;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// .setup을 치운다. 도중에 끊겨도 다음에 이어서 할 수 있게 old, new의 목록, new, 표식 순서로 지운다.
// old는 앞에서 하나씩 정리해 비어 있어야 한다. 남은 것이 있으면 지우지 않고 False를 돌려준다.
function ClearSetup: Boolean;
begin
  RemoveEmpty(Staging('old\models'));
  RemoveEmpty(Staging('old\vendor'));
  RemoveEmpty(Staging('old'));
  Result := not DirExists(Staging('old'));
  if not Result then
    Exit;
  TestPoint('cleared-old');
  DeleteOne(AppDir, '.setup\new\{#ListFile}');     // 표: 푼 새 버전의 목록
  TestPoint('cleared-list');
  Result := DeleteTree(Staging('new'));     // 표: 푼 새 버전
  DeleteTree(Staging('trash'));     // 표: 치워 둔 옛 버전
  // 아직 지울 수 없는 것이 trash에 있으면 표식과 함께 두고 다음에 지운다.
  if OnlyHas(AppDir + '\.setup', '{#MarkFile}') then begin
    DeleteOne(AppDir, '.setup\{#MarkFile}');     // 표: 표식 파일
    RemoveEmpty(AppDir + '\.setup');
  end;
end;

// 새 버전을 물리고 옛 버전을 제자리에 돌려놓는다. 도중에 끊긴 설치를 다음 실행에서 되돌릴 때도 쓴다.
// 옮긴 파일은 .setup\new에 남아 있지 않으므로, 지금 있는 파일만 보고도 어디까지 바꿨는지 알 수 있다.
// 돌려주는 값은 .setup까지 정리했는가이다.
function RollBack: Boolean;
var
  Paths, Sums, NewUnits, OldUnits, Saved: TStringList;
  Version, Name: String;
  I: Integer;
begin
  Result := True;
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  NewUnits := TStringList.Create;
  OldUnits := TStringList.Create;
  Saved := TStringList.Create;
  try
    // 목록을 물리지 못하면 새 버전이 온전히 들어간 그대로 둔다. 다음 실행이 이어서 마친다.
    if Swapped and not Move(AppDir + '\{#ListFile}', Staging('new\{#ListFile}')) then begin
      Result := False;
      Exit;
    end;
    // .setup\old는 바꾸기 직전에 만든다. 없으면 제자리의 파일은 아직 하나도 건드리지 않았다.
    if DirExists(Staging('old')) then begin
      ScanUnits(Saved, Staging('old'));
      if ReadList(AppDir + '\{#ListFile}', Paths, Sums, Version) or
         ReadList(Staging('old\{#ListFile}'), Paths, Sums, Version) then
        AddUnits(OldUnits, Paths);
      ReadList(Staging('new\{#ListFile}'), Paths, Sums, Version);
      AddUnits(NewUnits, Paths);
      PutAppExe(NewUnits, True);
      PutAppExe(Saved, False);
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
    LetGo;
    Swapped := False;
    // 새 버전의 폴더에 그 사이 사용자가 넣은 파일이 있으면 제자리에 돌려놓는다. Paths는 새 버전의 목록이다.
    if Result and DirExists(Staging('old')) and (Paths.Count > 0) then
      Result := SortOut(Staging('new'), '', AppDir, '', Paths, Sums);
    if Result then
      Result := ClearSetup
    else
      Log('되돌리지 못한 파일이 있음');
    TellGathered;
  finally
    Paths.Free;
    Sums.Free;
    NewUnits.Free;
    OldUnits.Free;
    Saved.Free;
  end;
end;

// 새 버전이 자리를 잡은 뒤 옛 버전을 지운다. 여기서 못 지운 것은 다음 설치나 제거 때 지운다.
function RemoveOldVersion: Boolean;
var
  Paths, Sums: TStringList;
  Version, Home: String;
begin
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  try
    if DirExists(Staging('old')) then begin
      Home := AppDir;
      // 옛 버전의 목록이 없으면 무엇이 우리 것인지 알 수 없다. 지우지 않고 한곳에 모아 둔다.
      if not ReadList(Staging('old\{#ListFile}'), Paths, Sums, Version) then
        Home := GatherFolder;
      SortOut(Staging('old'), '', Home, NewTrash, Paths, Sums);
      TestPoint('sorted-old');
      if OnlyHas(Staging('old'), '{#ListFile}') then
        DeleteOne(AppDir, '.setup\old\{#ListFile}');     // 표: 옛 버전의 목록
      Gathered := Gathered or ((Home <> AppDir) and DirExists(Home));
      TellGathered;
    end;
  finally
    Paths.Free;
    Sums.Free;
  end;
  Result := ClearSetup;
end;

// Folders 가운데 다른 곳을 가리키는 것이 있으면 알리고 True를 돌려준다.
function StopAtLink(const Folders: String): Boolean;
var
  Names: TArrayOfString;
  I: Integer;
begin
  Result := False;
  Names := StringSplit(Folders, ['|'], stAll);
  for I := 0 to GetArrayLength(Names) - 1 do
    if not Result and IsLink(AppDir + '\' + Names[I]) then begin
      Result := True;
      Tell('다른 곳으로 연결된 폴더가 있습니다', '아래 폴더가 가리키는 곳의 파일을 건드리지 않으려고 멈췄습니다. ' +
        '연결을 지우고 원래 폴더를 제자리에 돌려놓은 뒤 다시 실행하세요.'#13#10#13#10 + AppDir + '\' + Names[I]);
    end;
end;

const
  // 안에 든 것을 하나씩 옮기거나 지우는 폴더. 나머지는 통째로 옮기므로 연결이어도 연결만 움직인다.
  WorkFolders = 'uninstall|models|vendor|.setup|.setup\new|.setup\new\models|.setup\new\vendor|' +
    '.setup\old|.setup\old\models|.setup\old\vendor|.setup\trash';

// 설치를 시작했다는 표식. 내용까지 같아야 한다. 아니면 우리가 만든 .setup이 아니므로 건드리지 않는다.
function HasMark(const Folder: String): Boolean;
var
  Text: AnsiString;
begin
  Result := not IsLink(Folder + '\.setup') and LoadStringFromLockedFile(Folder + '\.setup\{#MarkFile}', Text) and (Text = MarkText);
end;

function PutMark: Boolean;
begin
  Result := ForceDirectories(AppDir + '\.setup');
  MakeWritable(Staging('{#MarkFile}'));
  Result := Result and SaveStringToFile(Staging('{#MarkFile}'), MarkText, False);
end;

// 앞선 설치가 도중에 끊겼으면 정리한다. 바꾸던 중이었으면 옛 버전으로 되돌린다.
function CleanInterrupted: Boolean;
begin
  Result := True;
  if not HasMark(AppDir) then
    Exit;
  Log('끊긴 설치를 정리함');
  // 목록은 맨 나중에 옮기므로, .setup\new에 목록이 없고 .setup\old만 있으면 새 버전이 다 들어간 뒤에 끊긴 것이다.
  if DirExists(Staging('old')) and not FileExists(Staging('new\{#ListFile}')) then
    Result := RemoveOldVersion
  else
    Result := RollBack;
end;

// 끊긴 설치가 uninstall에 남긴 것을 지운다. 새로 설치하는 중이면 못 쓰게 된 제거 프로그램도 지워야 Inno가 같은 이름으로 다시 만든다.
// 이때 폴더에 무엇이 있다면 우리가 설치한 폴더다(FolderAllowed).
procedure CleanUninstaller;
var
  Leftover: String;
begin
  Leftover := 'is-<u10>.tmp';
  if not Updating then
    Leftover := Leftover + '|' + Uninstaller;
  DeleteOnly(AppDir, 'uninstall', Leftover);     // 표: 끊긴 설치가 남긴 제거 프로그램
end;

// ---------------------------------------------------------------- 켜져 있는 앱

// 파일을 쓰기로 열 수 없는 이유. 열 수 있으면 0이다. 켜진 앱의 app.lock과 실행 중인 파일은 쓰기로 열 수 없다.
function WriteError(const FileName: String): Integer;
var
  Handle: THandle;
begin
  Result := 0;
  Handle := CreateFile(FileName, $40000000, 7, 0, 3, 0, 0);     // GENERIC_WRITE, 모든 공유, OPEN_EXISTING
  if Handle = THandle(-1) then
    Result := DLLGetLastError
  else
    CloseHandle(Handle);
end;

// 켜진 앱은 설정 폴더의 app.lock을 쓰기 공유 없이 열어 둔다. 파일의 첫 줄이 그 프로세스 번호다.
// 읽기 전용이어서 못 여는 것(접근 거부)은 켜져 있는 것이 아니다.
function LockOwner(var Held: Boolean): String;
var
  Text: AnsiString;
begin
  Result := '';
  Held := WriteError(DataDir + '\app.lock') = ERROR_SHARING_VIOLATION;
  if Held and LoadStringFromLockedFile(DataDir + '\app.lock', Text) then
    Result := Trim(Copy(String(Text), 1, Pos(#10, String(Text))));
end;

// 연결된 폴더(junction)를 따라간 실제 경로. Windows가 알려 주는 프로세스의 경로가 이 모양이다. 없는 파일이면 ''이다.
function RealPath(const Path: String): String;
var
  Handle: THandle;
  Size: DWORD;
begin
  Result := '';
  Handle := CreateFile(Path, 0, 7, 0, 3, $02000000, 0);     // OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
  if Handle = THandle(-1) then
    Exit;
  SetLength(Result, 2000);
  Size := GetFinalPathNameByHandle(Handle, Result, 2000, 0);
  CloseHandle(Handle);
  if Size >= 2000 then
    Size := 0;
  Result := Copy(Result, 5, Integer(Size) - 4);             // 앞의 \\?\를 뗀다
end;

function ProcessPath(const Process: THandle): String;
var
  Size: DWORD;
begin
  Size := 2000;
  SetLength(Result, Size);
  if not QueryFullProcessImageName(Process, 0, Result, Size) then
    Size := 0;
  SetLength(Result, Size);
  // 짧은 이름(8.3)으로 실행했으면 경로도 짧은 이름으로 온다.
  if Pos('~', Result) > 0 then
    Result := RealPath(Result);
end;

// 켜진 프로세스의 번호와 실행한 파일의 실제 경로
procedure ListProcesses(const Ids, Paths: TStringList);
var
  Buffer: INT_PTR;
  Used, I, Id: DWORD;
  Process: THandle;
begin
  Buffer := LocalAlloc($40, 65536);
  if EnumProcesses(Buffer, 65536, Used) then
    for I := 0 to (Used div 4) - 1 do begin
      GetDWORD(Id, Buffer + I * 4, 4);
      Process := OpenProcess($1000, False, Id);     // PROCESS_QUERY_LIMITED_INFORMATION
      if Process <> 0 then begin
        Ids.Add(IntToStr(Id));
        Paths.Add(ProcessPath(Process));
        CloseHandle(Process);
      end;
    end;
  LocalFree(Buffer);
end;

// Folder 안에서 실행한 프로그램이면 Folder에서의 경로, 아니면 ''. Folder 안의 연결 너머에서 실행한 것은 실제 경로가 달라 ''이다.
function PathInside(const Folder, Path: String): String;
var
  Root: String;
begin
  Result := '';
  Root := RealPath(Folder);
  if (Root <> '') and (CompareText(Copy(Path, 1, Length(Root) + 1), Root + '\') = 0) then
    Result := Copy(Path, Length(Root) + 2, Length(Path));
end;

// 실행 중인 파일이 이 폴더에 설치한(앱이 받은) 그대로인가. 이름과 자리가 같아도 내용이 다르면 사용자의 프로그램이다.
// 끝내도 되는지 정하는 일이라 고친 시각을 믿지 않고 해시를 계산한다. 기다리는 동안 여러 번 부르므로 한 번 본 파일은 결과를 적어 둔다.
function IsOurProgram(const Path: String): Boolean;
var
  Name, Key, Version: String;
  Paths, Sums: TStringList;
  Unread: Boolean;
  I, K: Integer;
begin
  Result := False;
  Name := PathInside(AppDir, Path);
  // 실행한 뒤 폴더째 옮겨지면 Windows는 옛 경로를 그대로 알려 준다. 그 자리의 파일을 쓰기로 열 수 있으면 실행 중인 파일이 아니다.
  if (Name = '') or (WriteError(Path) = 0) then
    Exit;
  Key := Path + '|' + Stamp(Path);
  if Judged = nil then
    Judged := TStringList.Create;
  Result := Judged.IndexOf('+' + Key) >= 0;
  if Result or (Judged.IndexOf('-' + Key) >= 0) then
    Exit;
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  try
    for K := 1 to 4 do begin
      case K of
        1: ReadParts(Paths, Sums);
        2: ReadList(AppDir + '\{#ListFile}', Paths, Sums, Version);
        3: ReadList(Staging('old\{#ListFile}'), Paths, Sums, Version);     // 바꾸던 중에 끊긴 설치
        4: ReadList(Staging('new\{#ListFile}'), Paths, Sums, Version);
      end;
      I := Paths.IndexOf(Name);
      if not Result and (I >= 0) then
        Result := IsIntact(Path, Copy(Sums[I], 1, Pos('|', Sums[I]) + 64), Unread);
    end;
  finally
    Paths.Free;
    Sums.Free;
  end;
  if Result then
    Judged.Add('+' + Key)
  else
    Judged.Add('-' + Key);
end;

// Folder 안에서 실행 중인 프로그램을 한 줄씩 적는다.
function ProgramsIn(const Folder: String): String;
var
  Ids, Paths: TStringList;
  I: Integer;
begin
  Result := '';
  Ids := TStringList.Create;
  Paths := TStringList.Create;
  try
    ListProcesses(Ids, Paths);
    for I := 0 to Paths.Count - 1 do
      if PathInside(Folder, Paths[I]) <> '' then
        Result := Result + #13#10 + Paths[I];
  finally
    Ids.Free;
    Paths.Free;
  end;
  if Result <> '' then
    Result := #13#10#13#10'닫아야 하는 프로그램:' + Result;
end;

// Apps: 이 폴더의 앱과, 설정을 쓰고 있는 다른 폴더의 앱(전에 ZIP으로 쓰던 것). Parts: 이 폴더의 엔진과 FFmpeg.
procedure FindRunning(const Apps, Parts: TStringList);
var
  Ids, Paths: TStringList;
  Owner: String;
  Held, IsApp: Boolean;
  I: Integer;
begin
  Apps.Clear;
  Parts.Clear;
  Owner := LockOwner(Held);
  Ids := TStringList.Create;
  Paths := TStringList.Create;
  try
    ListProcesses(Ids, Paths);
    for I := 0 to Ids.Count - 1 do begin
      IsApp := CompareText(ExtractFileName(Paths[I]), '{#AppExe}') = 0;
      if IsApp and ((Ids[I] = Owner) or IsOurProgram(Paths[I])) then
        Apps.Add(Ids[I])
      else if not IsApp and IsOurProgram(Paths[I]) then
        Parts.Add(Ids[I]);
    end;
  finally
    Ids.Free;
    Paths.Free;
  end;
  // 소스에서 실행한 앱처럼 이름을 확인할 수 없는 것이 설정을 쓰고 있다. 닫지는 못하고 알리기만 한다.
  if Held and (Apps.Count = 0) then
    Apps.Add('0');
end;

// Windows가 로그오프할 때와 같은 방법으로 닫아 달라고 한다. 앱은 트레이의 [종료]와 같은 순서로 끝난다.
// 두 번째로 켠 앱은 "이미 실행 중"이라는 안내 창만 띄우고 있어 이 신호로 끝나지 않는다. 그 창은 [X]를 누른 것처럼 닫는다.
function AskToClose(const Apps: TStringList): Boolean;
var
  Wnd: HWND;
  Id: DWORD;
  Reply: DWORD_PTR;
  Windows, Notices: TStringList;
  Owner: String;
  Held: Boolean;
  I: Integer;
begin
  Owner := LockOwner(Held);
  Windows := TStringList.Create;
  Notices := TStringList.Create;
  try
    Wnd := FindWindowEx(0, 0, 0, 0);
    while Wnd <> 0 do begin
      GetWindowThreadProcessId(Wnd, Id);
      if Apps.IndexOf(IntToStr(Id)) >= 0 then begin
        Windows.Add(IntToStr(Wnd));
        if (IntToStr(Id) <> Owner) and ((GetWindowLong(Wnd, -16) and $80000) <> 0) then     // [X]가 있는 창(WS_SYSMENU)
          Notices.Add(IntToStr(Wnd));
      end;
      Wnd := FindWindowEx(0, Wnd, 0, 0);
    end;
    Result := Windows.Count > 0;
    for I := 0 to Windows.Count - 1 do
      SendMessageTimeout(StrToInt64(Windows[I]), WM_QUERYENDSESSION, 0, ENDSESSION_CLOSEAPP, SMTO_ABORTIFHUNG, 3000, Reply);
    for I := 0 to Windows.Count - 1 do
      SendMessageTimeout(StrToInt64(Windows[I]), WM_ENDSESSION, 1, ENDSESSION_CLOSEAPP, SMTO_ABORTIFHUNG, 3000, Reply);
    for I := 0 to Notices.Count - 1 do
      PostMessage(StrToInt64(Notices[I]), WM_CLOSE, 0, 0);
  finally
    Windows.Free;
    Notices.Free;
  end;
end;

// 내용이 설치한 그대로인 것만 끝낸다. 그 사이 번호가 다른 프로그램에 다시 쓰였을 수 있어 끝내기 직전에 확인한다.
procedure EndProcesses(const Ids: TStringList);
var
  I: Integer;
  Process: THandle;
  Path: String;
begin
  for I := 0 to Ids.Count - 1 do begin
    Process := OpenProcess($1001, False, StrToIntDef(Ids[I], 0));     // 끝내기, 경로 읽기
    if Process <> 0 then begin
      Path := ProcessPath(Process);
      if IsOurProgram(Path) then begin
        Log('남은 프로세스를 끝냄: ' + Path);
        TerminateProcess(Process, 1);
      end;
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
    Breathe(200);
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
      // 앱은 끝났는데 엔진만 남았다. 이 폴더의 것만 끝낸다.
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
          '화면 오른쪽 아래, 시계 옆의 {#AppName} 아이콘을 마우스 오른쪽 단추로 누르고 [종료]를 누르세요. 아이콘이 안 보이면 ^를 먼저 누르세요. ' +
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

// 이 폴더의 앱 파일로 실행 중인 것이 있는가
function AppIsRunning: Boolean;
var
  Ids, Paths: TStringList;
  I: Integer;
begin
  Result := False;
  Ids := TStringList.Create;
  Paths := TStringList.Create;
  try
    ListProcesses(Ids, Paths);
    for I := 0 to Paths.Count - 1 do
      if CompareText(PathInside(AppDir, Paths[I]), '{#AppExe}') = 0 then
        Result := True;
  finally
    Ids.Free;
    Paths.Free;
  end;
end;

// 앱을 닫고, LetGo를 부를 때까지 다시 켜지 못하게 한다. 파일을 바꾸거나 지우는 동안, 특히 잠긴 파일을 기다리는 몇 초 사이에 켜면 앱은 켜진 채
// 파일만 바뀌기 때문이다.
function CloseAndHold(const Reason: String; const Silent: Boolean): Boolean;
var
  Apps, Parts: TStringList;
  Started: Boolean;
begin
  Apps := TStringList.Create;
  Parts := TStringList.Create;
  try
    repeat
      Result := EnsureClosed(Reason, Silent);
      if not Result then
        Exit;
      Hold(AppDir + '\{#AppExe}');
      Started := AppIsRunning;
      if Started then begin
        // 잡기 바로 전에 켠 앱이면 다시 닫는다. 그 이름으로 도는 사용자의 프로그램이면 그대로 둔다(IsOurProgram).
        LetGo;
        FindRunning(Apps, Parts);
        Started := (Apps.Count > 0) or (Parts.Count > 0);
        if not Started then
          Hold(AppDir + '\{#AppExe}');
      end;
    until not Started;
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

// 파일 속성의 제품 이름
function ProductName(const FileName: String): String;
var
  Info, Value: INT_PTR;
  Ignored, Language: DWORD;
  Size: UINT;
  Table: String;
begin
  Result := '';
  Size := GetFileVersionInfoSize(FileName, Ignored);
  Info := LocalAlloc($40, Size + 2);
  try
    if GetFileVersionInfo(FileName, 0, Size, Info) then
      if VerQueryValue(Info, '\VarFileInfo\Translation', Value, Size) then begin
        GetDWORD(Language, Value, 4);
        Table := Format('\StringFileInfo\%.4x%.4x\', [Integer(Language and $FFFF), Integer(Language shr 16)]);
        if VerQueryValue(Info, Table + 'ProductName', Value, Size) then begin
          SetLength(Result, Size);
          GetText(Result, Value, Size);
          Result := Copy(Result, 1, Size - 1);
        end;
      end;
  finally
    LocalFree(Info);
  end;
end;

// Microsoft가 서명한 14.44 이상의 Visual C++ 재배포 패키지인가. 이름은 "Microsoft Visual C++ v14 Redistributable (x64) - 14.50.35719" 모양이다.
function RuntimeFileTrusted(const FileName: String): Boolean;
var
  Major, Minor: Cardinal;
  Product: String;
begin
  Product := ProductName(FileName);
  Log('제품 이름: ' + Product);
  Result := SignedByMicrosoft(FileName) and GetVersionNumbers(FileName, Major, Minor) and (Major >= (14 shl 16) or 44) and
    (Pos('Microsoft Visual C++ ', Product) = 1) and (Pos('Redistributable (x64)', Product) > 0);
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
    DeleteFile(FileName);     // 표: 받은 Microsoft 런타임 설치 파일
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
    WaitPage.SetText('{#AppName}에 필요한 Microsoft 파일을 설치하고 있습니다.', '{#RuntimeName}');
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
        Title := '필요한 Microsoft 파일을 받지 못했습니다';
        Text := Text + '인터넷 연결을 확인하고 [다시 시도]를 누르세요.'#13#10#13#10 +
          '이 PC에서 인터넷을 쓸 수 없으면 다른 PC에서 아래 주소의 파일을 받아 옮긴 뒤 먼저 실행하세요. ' +
          '그다음 이 설치 파일을 다시 실행하면 됩니다.'#13#10'{#RuntimeUrl}';
      end;
      rtUntrusted: begin
        Title := '받은 파일이 Microsoft의 것인지 확인하지 못했습니다';
        Text := Text + '그래서 실행하지 않고 지웠습니다. 받으려던 것은 {#RuntimeName} 14.44 이상입니다. ' +
          '회사나 학교 네트워크라면 다른 네트워크에서 [다시 시도]를 누르세요.';
      end;
      rtDeclined: begin
        Title := '필요한 Microsoft 파일을 설치하지 못했습니다';
        Text := Text + '권한을 묻는 창에서 [예]를 눌러야 설치할 수 있습니다. [다시 시도]를 누르면 다시 묻습니다.'#13#10#13#10 +
          '관리자 암호를 물으면 이 PC를 관리하는 사람에게 부탁하세요.';
      end;
      rtRestart: begin
        Tell('Windows를 다시 시작해야 합니다', '{#AppName}에 필요한 {#RuntimeName}의 설치를 마치려면 Windows를 다시 시작해야 합니다. ' +
          '다시 시작한 뒤 이 설치 파일을 다시 실행하세요.');
        Exit;
      end;
    else
      Title := '필요한 Microsoft 파일을 설치하지 못했습니다';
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

function CleanFolder(const Text: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Trim(Text));
end;

function HasList(const Folder: String; var Version: String): Boolean;
var
  Paths, Sums: TStringList;
begin
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  try
    Result := ReadList(Folder + '\{#ListFile}', Paths, Sums, Version);
  finally
    Paths.Free;
    Sums.Free;
  end;
end;

// 우리가 설치한 폴더인가. 이름이 아니라 내용을 본다: 온전한 목록, 끊긴 설치의 표식, 이 앱의 제거 기록 가운데 하나가 있어야 한다.
// Inno Setup의 제거 기록은 앞 64자가 종류, 그다음 128자가 AppId다. 목록이 없어진 폴더를 덮어 설치해 고칠 때 이것으로 알아본다.
function IsOurs(const Folder: String): Boolean;
var
  Version: String;
  Text: AnsiString;
begin
  Result := HasList(Folder, Version) or HasMark(Folder) or
    (LoadStringFromLockedFile(Folder + '\uninstall\unins000.dat', Text) and (Pos('Inno Setup Uninstall Log', Text) = 1) and
     (Copy(Text, 65, Length('{#AppName}') + 1) = '{#AppName}'#0));
end;

// 비어 있거나 없는 폴더인가
function IsEmpty(const Folder: String): Boolean;
begin
  Result := OnlyHas(Folder, '');
end;

// Folder 자신이나, 아직 없으면 그 위에서 처음 만나는 있는 폴더
function NearestFolder(const Folder: String): String;
begin
  Result := Folder;
  while not DirExists(Result) and (Result <> ExtractFileDir(Result)) do
    Result := ExtractFileDir(Result);
end;

// 임시 폴더를 만들어 본다. 있던 것은 건드리지 않는다.
function CanWrite(const Folder: String): Boolean;
var
  Probe: String;
begin
  Result := False;
  try
    Probe := GenerateUniqueName(NearestFolder(Folder), '.tmp');
    Result := not FileExists(Folder) and CreateDir(Probe) and RemoveDir(Probe);     // 표: 쓸 수 있는지 보려고 만든 폴더
  except
    Log('쓸 수 없음: ' + GetExceptionMessage);
  end;
end;

function FreeBytes(const Folder: String; var Free: Int64): Boolean;
var
  Total: Int64;
begin
  Result := GetSpaceOnDisk64(NearestFolder(Folder), Free, Total);
end;

function NeededBytes: Int64;
begin
  // 옛 버전은 새 버전이 자리를 잡은 뒤에 지우므로 덮어 설치할 때도 같은 공간이 필요하다.
  Result := StrToInt64('{#NeedBytes}') + 314572800;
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
  Warning: TNewStaticText;
  OldVersion: String;
  Order: Integer;
  Old, New: Int64;
begin
  Updating := (WizardForm.PrevAppDir <> '') and IsOurs(CleanFolder(WizardForm.PrevAppDir));
  if Updating then
    WizardForm.DirEdit.Text := CleanFolder(WizardForm.PrevAppDir);
  HadStartMenu := FileExists(ExpandConstant('{userprograms}\{#AppName}.lnk'));
  HadDesktop := FileExists(ExpandConstant('{userdesktop}\{#AppName}.lnk'));

  DownloadPage := CreateDownloadPage('필요한 Microsoft 파일 받기',
    'Microsoft에서 {#RuntimeName} 파일을 받습니다.', nil);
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
  UpdateNote := NewLabel(WizardForm.ReadyPage, 0);
  UpdateNote.Height := ScaleY(64);
  if Updating then begin
    HasList(CleanFolder(WizardForm.PrevAppDir), OldVersion);
    UpdateName := '업데이트';
    UpdateButton := '업데이트(&U)';
    UpdateTitle := '{#AppVersion} 버전을 설치합니다.';
    if StrToVersion(OldVersion, Old) and StrToVersion('{#AppVersion}', New) then begin
      Order := ComparePackedVersion(Old, New);
      if Order = 0 then begin
        UpdateName := '다시 설치';
        UpdateButton := '다시 설치(&U)';
        UpdateTitle := '같은 버전(' + OldVersion + ')이 이미 있습니다. 앱의 파일을 새로 넣습니다.';
      end else if Order < 0 then
        UpdateTitle := OldVersion + ' 버전을 {#AppVersion} 버전으로 바꿉니다.'
      else begin
        Lower := True;
        UpdateName := '낮은 버전으로 바꾸기';
        UpdateButton := '낮은 버전 설치(&U)';
        UpdateTitle := '지금 설치된 ' + OldVersion + '보다 낮은 {#AppVersion} 버전으로 바꿉니다.';
        Warning := NewLabel(WizardForm.ReadyPage, 0);
        Warning.Font.Style := [fsBold];
        Warning.Caption := '지금 설치된 ' + OldVersion + '이 더 새 버전입니다. 일부러 낮추려는 것이 아니면 [취소]를 누르세요.'#13#10 +
          '낮은 버전은 새 버전에서 바꾼 설정이나 색인을 읽지 못할 수 있습니다.';
        Warning.AdjustHeight;
        UpdateText.Top := Warning.Height + ScaleY(14);
      end;
    end;
    UpdateText.Caption := WizardForm.DirEdit.Text + #13#10#13#10 +
      '설정과 색인(미리 읽어 둔 검색 자료), 따로 받은 영상·녹음 부품과 받아쓰기 부품은 그대로 둡니다.';
    UpdateText.AdjustHeight;
    UpdateNote.Top := UpdateText.Top + UpdateText.Height + ScaleY(14);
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
  WizardForm.RunList.Offset := ScaleX(4);      // 기본값으로는 확대한 화면에서 확인란의 왼쪽 테두리가 잘린다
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
  W: Integer;
begin
  if (CurPageID = wpSelectDir) or (CurPageID = wpReady) then begin
    Note := '';
    if not RuntimeReady then
      Note := '{#AppName}에 필요한 Microsoft 파일이 이 PC에 없거나 오래되어 먼저 받아 설치합니다(약 19MB, 인터넷 필요). ' +
        'Windows가 {#RuntimeName}을 허용할지 물으면 [예]를 누르세요.';
    FolderNote.Caption := Note;
    UpdateNote.Caption := Note;
    if CurPageID = wpSelectDir then begin
      ShowSpace;
      WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
    end else begin
      WizardForm.PageNameLabel.Caption := UpdateName;
      WizardForm.PageDescriptionLabel.Caption := UpdateTitle;
      WizardForm.NextButton.Caption := UpdateButton;
      W := WizardForm.CalculateButtonWidth([UpdateButton, WizardForm.CancelButton.Caption]);
      WizardForm.NextButton.Left := WizardForm.NextButton.Left + WizardForm.NextButton.Width - W;
      WizardForm.NextButton.Width := W;
      // 낮은 버전으로 바꾸는 일은 Enter로 지나치지 않게 한다.
      if Lower and not WizardSilent then
        WizardForm.ActiveControl := WizardForm.CancelButton;
    end;
  end;
end;

// 여기서는 아무것도 지우거나 바꾸지 않는다. 비어 있거나 우리가 설치한 폴더에만 설치한다.
function FolderAllowed: Boolean;
begin
  Result := False;
  if Length(AppDir) > MaxAppDir then begin
    Tell('폴더 경로가 너무 깁니다', Format('%d자 이하인 폴더를 고르세요.', [MaxAppDir]));
    Exit;
  end;
  if not IsEmpty(AppDir) and not IsOurs(AppDir) then begin
    WizardForm.DirEdit.Text := AppDir + '\{#AppName}';
    Tell('다른 파일이 있는 폴더입니다', '파일이 섞이지 않게 그 안의 새 폴더로 바꿔 적었습니다. 맞으면 [설치]를 다시 누르고, 아니면 다른 폴더를 고르세요. ' +
      '압축을 풀어 쓰던 {#AppName} 폴더에는 덮어 설치하지 않습니다. 설정과 색인(미리 읽어 둔 검색 자료)은 다른 곳에 있어 그대로 이어집니다.'#13#10#13#10 +
      '고른 폴더: ' + AppDir + #13#10'설치할 폴더: ' + WizardForm.DirEdit.Text);
    Exit;
  end;
  if StopAtLink(WorkFolders) then
    Exit;
  if not HasMark(AppDir) and not IsEmpty(AppDir + '\.setup') then begin
    Tell('설치할 때 쓰는 폴더가 이미 있습니다', '아래 폴더는 {#AppName}이 만든 것이 아니어서 그대로 두었습니다. ' +
      '다른 곳으로 옮긴 뒤 다시 실행하세요.'#13#10#13#10 + AppDir + '\.setup');
    Exit;
  end;
  Result := CanWrite(AppDir);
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

const
  CloseReason = '설치하려면 {#AppName}을 닫아야 합니다. 설정과 색인(미리 읽어 둔 검색 자료)은 그대로 남습니다.';

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Cleaned: Boolean;
begin
  // 화면 없이 설치할 때는 건너뛴 화면에서도 불린다. 실제로 거치는 화면에서 한 번만 확인한다.
  Result := (Updating and (CurPageID <> wpReady)) or (not Updating and (CurPageID <> wpSelectDir));
  if Result then
    Exit;
  // 여기서는 사용자의 폴더를 바꾸지 않는다. 끊긴 설치를 되돌리는 일만 공간을 확인하기 전에 한다: 그래야 앱이 다시 켜지고 푼 만큼 공간도 돌아온다.
  AppDir := CleanFolder(WizardForm.DirEdit.Text);
  if (Length(AppDir) < 4) or (Copy(AppDir, 2, 2) <> ':\') then begin
    Tell('폴더 경로가 올바르지 않습니다', 'C:\로 시작하는 전체 경로를 적거나 [찾아보기]로 고르세요.');
    Exit;
  end;
  AppDir := ExpandFileName(AppDir);
  WizardForm.DirEdit.Text := AppDir;
  if not FolderAllowed then
    Exit;
  WaitPage.SetText('{#AppName}이 닫히기를 기다리고 있습니다.', '');
  // 끊긴 설치를 되돌리면 파일이 바뀌므로 그때는 앱부터 닫는다.
  if HasMark(AppDir) and not CloseAndHold(CloseReason, WizardSilent) then
    Exit;
  WaitPage.SetText('지난번에 끝내지 못한 설치를 정리하고 있습니다.', '');
  WaitPage.Show;
  try
    Cleaned := CleanInterrupted;
  finally
    WaitPage.Hide;
    LetGo;
  end;
  if not Cleaned then begin
    Tell('지난번 설치를 정리하지 못했습니다', '설치 폴더의 파일을 쓰고 있는 프로그램을 닫거나 Windows를 다시 시작한 뒤 다시 실행하세요.'#13#10#13#10 + AppDir);
    Exit;
  end;
  TestPoint('cleaned');
  if not SpaceEnough or not EnsureRuntime then
    Exit;
  WaitPage.SetText('{#AppName}이 닫히기를 기다리고 있습니다.', '');
  Result := EnsureClosed(CloseReason, WizardSilent);
end;

// ---------------------------------------------------------------- 설치 진행

procedure SwapFailed(const Text: String);
begin
  Tell('새 버전으로 바꾸지 못했습니다', Text);
  Abort;
end;

// 목록이 없으면 무엇이 우리 것인지 알 수 없다. 받은 부품만 두고 있던 것을 모두 바꿀 대상에 넣는다. 나중에 '이전 파일'에 모은다.
procedure AddUnknown(const Units: TStringList);
var
  Found, Keep, Sums: TStringList;
  I: Integer;
begin
  Found := TStringList.Create;
  Keep := TStringList.Create;
  Sums := TStringList.Create;
  try
    ReadParts(Found, Sums);
    AddUnits(Keep, Found);
    Keep.Add('.setup');
    Keep.Add('uninstall');
    Keep.Add('{#ListFile}');
    Keep.Add(ExtractFileName(GatherFolder));
    Found.Clear;
    ScanUnits(Found, AppDir);
    for I := 0 to Found.Count - 1 do
      if (Keep.IndexOf(Found[I]) < 0) and (Units.IndexOf(Found[I]) < 0) then
        Units.Add(Found[I]);
  finally
    Found.Free;
    Keep.Free;
    Sums.Free;
  end;
end;

// Inno는 맨 끝에 제거 프로그램을 새것으로 바꾼다. 4초 안에 못 바꾸면 다시 할지 묻고, 화면 없이 설치할 때는 그만둔다. 방금 실행한 제거 프로그램은
// 끝난 뒤에도 Windows가 더 붙들고 있을 수 있어(ARM64의 x64 변환 캐시, 백신) 아무도 쓰지 않을 때까지 15초까지 먼저 기다린다. 그 뒤는 Inno에 맡긴다.
procedure WaitForUninstaller;
var
  Handle: THandle;
  Error, I: Integer;
begin
  for I := 1 to 60 do begin
    Handle := CreateFile(ExpandConstant('{uninstallexe}'), $40010000, 0, 0, 3, 0, 0);     // 쓰기와 지우기, 공유 없음, OPEN_EXISTING
    Error := DLLGetLastError;
    if Handle <> THandle(-1) then
      CloseHandle(Handle);
    if (Handle <> THandle(-1)) or (Error <> ERROR_SHARING_VIOLATION) then
      Break;
    Wait(I, ExpandConstant('{uninstallexe}'));
  end;
  WaitOver;
end;

procedure SwapIn;
var
  NewPaths, NewSums, OldPaths, OldSums, NewUnits, Units: TStringList;
  Version: String;
  Size: Int64;
  I: Integer;
begin
  // 여기부터는 그만둘 수 없다. 기다리는 동안 창은 움직이지만 [취소]는 눌리지 않는다.
  WizardForm.CancelButton.Enabled := False;
  // 푸는 동안 앱을 켰을 수 있다.
  if not CloseAndHold('설치를 마치려면 {#AppName}을 닫아야 합니다. 설정과 색인(미리 읽어 둔 검색 자료)은 그대로 남습니다.', WizardSilent) then
    Abort;
  WaitForUninstaller;
  NewPaths := TStringList.Create;
  NewSums := TStringList.Create;
  OldPaths := TStringList.Create;
  OldSums := TStringList.Create;
  NewUnits := TStringList.Create;
  Units := TStringList.Create;
  try
    if not ReadList(Staging('new\{#ListFile}'), NewPaths, NewSums, Version) then
      SwapFailed('설치 파일이 손상되었습니다. 다시 받아 실행하세요.');
    for I := 0 to NewPaths.Count - 1 do
      if not FileSize64(Staging('new\' + NewPaths[I]), Size) or (Pos(IntToStr(Size) + '|', NewSums[I]) <> 1) then
        SwapFailed('방금 푼 파일이 없어졌거나 바뀌었습니다. 백신 프로그램이 막았는지 확인하세요.'#13#10#13#10 + NewPaths[I]);
    AddUnits(NewUnits, NewPaths);
    AddUnits(Units, NewPaths);
    if ReadList(AppDir + '\{#ListFile}', OldPaths, OldSums, Version) then
      AddUnits(Units, OldPaths)
    else
      AddUnknown(Units);
    PutAppExe(Units, False);
    // 목록은 맨 나중에 바꾼다. .setup\new에 목록이 남아 있으면 바꾸던 중에 끊긴 것이다.
    NewUnits.Add('{#ListFile}');
    Units.Add('{#ListFile}');
    ForceDirectories(Staging('old'));
    for I := 0 to Units.Count - 1 do begin
      if Exists(AppDir + '\' + Units[I]) and not Move(AppDir + '\' + Units[I], Staging('old\' + Units[I])) then
        SwapFailed('다른 프로그램이 쓰고 있는 파일이 있습니다. 그 프로그램을 닫거나 Windows를 다시 시작한 뒤 다시 실행하세요.'#13#10#13#10 +
          AppDir + '\' + Units[I] + ProgramsIn(AppDir + '\' + Units[I]));
      TestPoint('lifted ' + Units[I]);
      // 새 실행 파일도 목록까지 다 바꿀 때까지 켜지 못하게 한다.
      if CompareText(Units[I], '{#AppExe}') = 0 then
        Hold(Staging('new\{#AppExe}'));
      if (NewUnits.IndexOf(Units[I]) >= 0) and not Move(Staging('new\' + Units[I]), AppDir + '\' + Units[I]) then
        SwapFailed('파일을 옮기지 못했습니다. 백신 프로그램이 막았는지 확인하세요.'#13#10#13#10 + AppDir + '\' + Units[I]);
    end;
    LetGo;
    Swapped := True;
  finally
    NewPaths.Free;
    NewSums.Free;
    OldPaths.Free;
    OldSums.Free;
    NewUnits.Free;
    Units.Free;
  end;
end;

// [Icons]에서 부른다. 이때 난 Abort는 Inno가 설치 전체를 되돌리는 신호로 받는다.
function NewVersionExe(Param: String): String;
begin
  if not Swapped then
    try
      SwapIn;
    except
      // Inno는 바로 가기를 만들다 난 다른 오류는 적기만 하고 넘어간다. 어떤 오류든 되돌리게 한다.
      Log('새 버전으로 바꾸지 못함: ' + GetExceptionMessage);
      Abort;
    end;
  Result := AppDir + '\{#AppExe}';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Find: TFindRec;
begin
  if CurStep = ssInstall then begin
    AppDirExisted := DirExists(AppDir);
    Started := True;
    // 파일을 풀기 전에 표식부터 만든다. 끊긴 뒤에 이 표식을 보고 정리한다.
    if not PutMark then begin
      Tell('설치 폴더에 쓸 수 없습니다', AppDir);
      Abort;
    end;
    CleanUninstaller;
    // Inno는 이 파일들을 고쳐 쓴다. 읽기 전용이 되어 있으면 업데이트도 제거도 실패한다.
    if FindFirst(AppDir + '\uninstall\*', Find) then
      try
        repeat
          if FitsAny(Find.Name, Uninstaller) then
            MakeWritable(AppDir + '\uninstall\' + Find.Name);
        until not FindNext(Find);
      finally
        FindClose(Find);
      end;
  end else if CurStep = ssPostInstall then begin
    Done := True;
    RemoveOldVersion;
  end;
end;

procedure DeinitializeSetup;
var
  Link: String;
  Closed: Boolean;
begin
  if not Started or Done then
    Exit;
  // 취소했거나 실패했다. Inno가 되돌린 뒤에 불린다. 새 버전을 다 넣은 뒤였으면 그 사이 앱을 켰을 수 있다.
  if Swapped then
    Closed := CloseAndHold('설치를 마치지 못해 전에 쓰던 버전으로 되돌립니다. 그러려면 {#AppName}을 닫아야 합니다.', WizardSilent)
  else
    Closed := True;
  if not Closed or not RollBack then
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
    RemoveEmpty(AppDir + '\uninstall');
    if not AppDirExisted then
      RemoveEmpty(AppDir);
  end;
end;

// ---------------------------------------------------------------- 제거

var
  ToldLeft: String;                   // 지우지 못했다고 이미 알린 폴더들
  RemoveData, RemoveOld: Boolean;     // 지우기로 했는가: 설정과 색인, 예전 이름으로 쓰던 것

function InitializeUninstall: Boolean;
var
  Version, Folders: String;
begin
  Result := False;
  AppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if CheckForMutexes('{#AppName}Setup') then begin
    Tell('{#AppName} 설치 창이 열려 있습니다', '설치를 마치거나 닫은 뒤 다시 제거하세요.');
    Exit;
  end;
  // Inno는 uninstall이 가리키는 곳의 제거 프로그램과 기록을 지운다. 바꾸던 중에 끊긴 설치가 있으면 되돌리면서 만질 폴더도 모두 본다.
  Folders := 'uninstall';
  if HasMark(AppDir) and DirExists(Staging('old')) then
    Folders := WorkFolders;
  if StopAtLink(Folders) then
    Exit;
  // 앱을 손으로 지운 뒤라면 목록이 없어도 등록과 바로 가기는 지울 수 있게 한다. 표식이 있으면 끊긴 설치를 되돌려 목록을 되찾는다.
  Result := HasList(AppDir, Version) or HasMark(AppDir) or not (FileExists(AppDir + '\{#AppExe}') or FileExists(AppDir + '\{#ListFile}'));
  if not Result then
    Tell('설치한 파일의 목록이 없거나 손상되었습니다', '무엇을 지워야 하는지 알 수 없어 아무것도 지우지 않고 멈췄습니다. ' +
      '{#AppName} 설치 파일을 다시 실행해 덮어 설치한 뒤 제거하세요.');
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

// 폴더에 무엇이든(파일이나 연결) 남아 있는가. 연결 너머는 보지 않는다.
function HasFiles(const Folder: String): Boolean;
var
  Find: TFindRec;
begin
  Result := False;
  if FindFirst(Folder + '\*', Find) then
    try
      repeat
        if (Find.Name <> '.') and (Find.Name <> '..') then
          Result := not IsFolder(Find, Folder + '\' + Find.Name) or HasFiles(Folder + '\' + Find.Name);
      until Result or not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

// 앱에서 따로 받은 부품이 설치 폴더에 있는가
function HasParts: Boolean;
var
  Paths, Sums: TStringList;
  I: Integer;
begin
  Result := False;
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  try
    ReadParts(Paths, Sums);
    for I := 0 to Paths.Count - 1 do
      Result := Result or FileExists(AppDir + '\' + Paths[I]);
  finally
    Paths.Free;
    Sums.Free;
  end;
end;

// 앱이 등록한 로그인 시 실행 항목. 다른 폴더의 NoseOut이나 다른 프로그램이 만든 항목은 두고 나온다.
procedure RemoveStartup;
var
  Value: String;
begin
  if RegQueryStringValue(HKCU, RunKey, '{#AppName}', Value) and
     (CompareText(Trim(Value), '"' + AppDir + '\{#AppExe}" --startup') = 0) then begin
    RegDeleteValue(HKCU, RunKey, '{#AppName}');     // 표: 로그인 시 실행 항목
    RegDeleteValue(HKCU, ApprovedKey, '{#AppName}');     // 표: 로그인 시 실행 항목
  end;
end;

// 받은 부품과, 받다가 끊긴 임시 폴더를 지운다.
// 받다가 끊긴 폴더에서는 앱과 같이 앱이 만드는 이름만 지운다(parts.py의 INSIDE). 모르는 파일이나 연결이 있으면 그것과 폴더는 남는다.
const
  StashFiles = 'in-use|download|ffmpeg.zip|engine.tar.gz|model.gguf';

function RemoveDownloads: Boolean;
var
  Paths, Sums: TStringList;
  Inner: TArrayOfString;
  Folder: String;
  I, K: Integer;
begin
  Inner := ['files', 'expanded'];
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  try
    ReadParts(Paths, Sums);
    Result := DeleteIntact(AppDir, Paths, Sums);     // 표: 받은 부품
    ListFolders(AppDir, '.ffmpeg-download-<h32>|.transcribe-download-<h32>', Paths);
    for I := 0 to Paths.Count - 1 do begin
      Result := DeleteOnly(AppDir, Paths[I], StashFiles) and Result;     // 표: 받다가 끊긴 폴더
      for K := 0 to GetArrayLength(Inner) - 1 do begin
        Folder := AppDir + '\' + Paths[I] + '\' + Inner[K];
        if DirExists(Folder) and not IsLink(Folder) then
          Result := DeleteTree(Folder) and Result;     // 표: 받다가 끊긴 폴더
      end;
      RemoveEmpty(AppDir + '\' + Paths[I]);
    end;
  finally
    Paths.Free;
    Sums.Free;
  end;
end;

// 앱이 설정 폴더에 만드는 이름만 지운다. 이 틀이 src와 맞는지는 tests/test_installer.py가 확인한다.
const
  DataFiles = 'settings.json|settings.json.<r8>.tmp|settings.json.bad|settings.json.bad-<d1>|' +
    'index.sqlite|index.sqlite-wal|index.sqlite-shm|index.sqlite-journal|index.sqlite.reading|' +
    'code.sqlite|code.sqlite-wal|code.sqlite-shm|code.sqlite-journal|code.sqlite.reading|' +
    'names.sqlite|names.sqlite-wal|names.sqlite-shm|names.sqlite-journal|' +
    'app.log|app.log.1|app.log.2|app.lock|startup-error.log|migrated-from-DigUpWin.json';

function RemoveSettings(const Dir: String): Boolean;
var
  Folders: TStringList;
  Kinds, Shapes: TArrayOfString;
  I, K: Integer;
begin
  Result := True;
  // 소리·장면·PDF를 읽을 때 만드는 임시 폴더(workdir.py). 앱과 같이, 모르는 파일이 하나라도 있으면 통째로 둔다.
  Kinds := ['audio', 'video', 'pdf', 'check'];
  Shapes := ['<h32>.wav', '<h32>.wav|frame-<h32>-<d6>.jpg', 'page-<d1>.png', 'control.png|control.wav'];
  Folders := TStringList.Create;
  try
    for K := 0 to GetArrayLength(Kinds) - 1 do begin
      ListFolders(Dir, 'noseout-' + Kinds[K] + '-<r8>', Folders);
      for I := 0 to Folders.Count - 1 do
        if OnlyHas(Dir + '\' + Folders[I], 'noseout-working|' + Shapes[K]) then
          Result := DeleteOnly(Dir, Folders[I], 'noseout-working|' + Shapes[K]) and Result;     // 표: 설정 폴더의 임시 폴더
    end;
  finally
    Folders.Free;
  end;
  Result := DeleteOnly(Dir, 'runtime', RuntimeCopies) and Result;     // 표: 설정과 색인
  Result := DeleteOnly(Dir, '', DataFiles) and Result;     // 표: 설정과 색인
end;

// 폴더에 앱이 만든 설정이나 색인이 있는가. 폴더가 연결이면 그 너머를 읽기만 한다.
function HasSettings(const Dir: String): Boolean;
var
  Find: TFindRec;
begin
  Result := False;
  if FindFirst(Dir + '\*', Find) then
    try
      repeat
        Result := ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0) and FitsAny(Find.Name, DataFiles) and
          (CompareText(Find.Name, 'app.lock') <> 0);
      until Result or not FindNext(Find);
    finally
      FindClose(Find);
    end;
end;

// 다른 곳으로 연결된 폴더가 어디를 가리키는지 적는다.
function LinkText(const Dir: String): String;
begin
  Result := RealPath(Dir);
  if Result = '' then
    Result := '찾을 수 없습니다. 옮겼거나 지웠거나 드라이브를 뺐을 수 있습니다.'
  else if Pos('UNC\', Result) = 1 then
    Result := '\' + Copy(Result, 4, Length(Result));
  Result := '연결: ' + Dir + #13#10'실제 폴더: ' + Result;
end;

// 설정 폴더가 다른 곳으로 연결되어 있으면 그곳이 누구의 폴더인지 가리려 하지 않고 하나도 지우지 않는다. 어디인지 알려 직접 지우게 한다.
// 물을 때 이미 알렸으면(AskAboutData) 여기에 오지 않는다. 묻지 않고 지우라고 했을 때(/REMOVEDATA)만 온다.
procedure TellLinkedSettings;
begin
  Tell('설정과 색인은 지우지 않았습니다', '설정 폴더가 다른 곳으로 연결되어 있어 그곳의 파일은 하나도 지우지 않았습니다. ' +
    '필요 없으면 실제 폴더를 열어 확인한 뒤 직접 지우세요.'#13#10#13#10 + LinkText(DataDir));
end;

var
  EraseChoice: TNewRadioButton;
  OldCheck: TNewCheckBox;

procedure ChoiceChanged(Sender: TObject);
begin
  if OldCheck = nil then
    Exit;
  OldCheck.Enabled := EraseChoice.Checked;
  if not EraseChoice.Checked then
    OldCheck.Checked := False;
end;

// Form의 Top 자리에 글을 놓고 그 아래의 자리를 돌려준다.
function AddText(const Form: TSetupForm; const Text: String; const Left, Top: Integer): Integer;
var
  Words: TNewStaticText;
begin
  Words := TNewStaticText.Create(Form);
  Words.Parent := Form;
  Words.AutoSize := False;
  Words.WordWrap := True;
  Words.ShowAccelChar := False;
  Words.Left := Left;
  Words.Top := Top;
  Words.Width := Form.ClientWidth - Left - ScaleX(20);
  Words.Caption := Text;
  Words.AdjustHeight;
  Result := Top + Words.Height;
end;

function AddChoice(const Form: TSetupForm; const Text: String; const Top: Integer): TNewRadioButton;
begin
  Result := TNewRadioButton.Create(Form);
  Result.Parent := Form;
  Result.Caption := Text;
  Result.Left := ScaleX(20);
  Result.Top := Top;
  Result.Width := Form.ClientWidth - ScaleX(40);
  Result.Height := ScaleY(20);
  Result.OnClick := @ChoiceChanged;
end;

// 설정과 색인을 남길지 묻는다. 예전 이름으로 쓰던 폴더는 있는 사람에게만, 지우기를 골랐을 때만 묻고 처음에는 꺼 둔다.
// 설정 폴더가 연결이면 지울 수 있는 것처럼 묻지 않고, 지우지 않는다고 처음부터 알린다.
procedure AskAboutData;
var
  Form: TSetupForm;
  KeepChoice: TNewRadioButton;
  Go, Stop: TNewButton;
  Y, W: Integer;
  Size: Int64;
  Text, Parts: String;
begin
  RemoveData := HasSwitch('/REMOVEDATA');
#ifdef Testing
  RemoveOld := RemoveData and HasSwitch('/TESTREMOVEOLD');
#endif
  if RemoveData or UninstallSilent or not (DirExists(DataDir) or HasSettings(OldDataDir)) then
    Exit;
  if HasParts then
    Parts := PartsGo;
  if IsLink(DataDir) then begin
    if Parts <> '' then
      Parts := #13#10#13#10 + Parts;
    Log('설정과 색인은 지우지 않습니다: ' + LinkText(DataDir));
    if SuppressibleTaskDialogMsgBox('설정과 색인은 지우지 않습니다', '설정과 색인(미리 읽어 둔 검색 자료)이 든 폴더가 다른 곳으로 연결되어 있어, {#AppName}을 제거해도 그곳의 파일은 그대로 남습니다. ' +
        '필요 없으면 제거한 뒤 실제 폴더를 열어 확인하고 직접 지우세요.'#13#10#13#10 + LinkText(DataDir) + Parts,
        mbInformation, MB_OKCANCEL, ['제거', '취소'], 0, IDOK) <> IDOK then
      Abort;
    Exit;
  end;
  Form := CreateCustomForm(ScaleX(460), ScaleY(300), False, True);
  Form.ClientWidth := ScaleX(460);      // 만들 때 적은 너비는 화면 배율만큼 한 번 더 늘어난다
  try
    Form.Caption := SetupMessage(msgUninstallAppTitle);
    Y := AddText(Form, '설정과 색인을 남길까요?', ScaleX(20), ScaleY(18));
    TNewStaticText(Form.Controls[0]).Font.Style := [fsBold];
    Y := AddText(Form, '색인은 {#AppName}이 빨리 찾으려고 미리 읽어 둔 검색 자료입니다. 어느 쪽을 골라도 내 파일은 그대로입니다.', ScaleX(20), Y + ScaleY(6));

    KeepChoice := AddChoice(Form, '남기기(&K)', Y + ScaleY(14));
    KeepChoice.Checked := True;
    Y := AddText(Form, '다시 설치하면 이어서 씁니다.', ScaleX(38), KeepChoice.Top + KeepChoice.Height);
    EraseChoice := AddChoice(Form, '지우기(&D)', Y + ScaleY(10));
    Y := AddText(Form, '다시 설치하면 검색할 폴더를 다시 고르고, 색인도 처음부터 만들어야 합니다.', ScaleX(38), EraseChoice.Top + EraseChoice.Height);
    if HasSettings(OldDataDir) then
      if IsLink(OldDataDir) then
        Y := AddText(Form, '예전 이름({#OldName})으로 쓰던 색인은 폴더가 다른 곳으로 연결되어 있어 지우지 않습니다. 남아 있으면 다시 설치했을 때 ' +
          '예전 설정과 색인이 돌아옵니다. 필요 없으면 직접 지우세요.'#13#10 + LinkText(OldDataDir), ScaleX(38), Y + ScaleY(8))
      else begin
        OldCheck := TNewCheckBox.Create(Form);
        OldCheck.Parent := Form;
        OldCheck.Caption := '예전 이름({#OldName})으로 쓰던 색인도 지우기(&O)';
        OldCheck.Left := ScaleX(38);
        OldCheck.Top := Y + ScaleY(8);
        OldCheck.Width := Form.ClientWidth - ScaleX(58);
        OldCheck.Height := ScaleY(20);
        OldCheck.Enabled := False;
        Y := AddText(Form, '남겨 두면 다시 설치했을 때 예전 설정과 색인이 돌아옵니다.', ScaleX(56), OldCheck.Top + OldCheck.Height);
      end;
    if DirExists(DataDir) then begin
      Size := FolderBytes(DataDir);
      if Size < 1048576 then
        Text := '1MB 미만'
      else if Size < 1073741824 then
        Text := IntToStr(Size div 1048576) + 'MB'
      else
        Text := Gigabytes(Size, True);
      Y := AddText(Form, '있는 곳: ' + DataDir + ' (' + Text + ')', ScaleX(20), Y + ScaleY(16));
    end;
    if Parts <> '' then
      Y := AddText(Form, '어느 쪽을 골라도 ' + Parts, ScaleX(20), Y + ScaleY(8));

    Go := TNewButton.Create(Form);
    Go.Parent := Form;
    Go.Caption := '제거(&R)';
    Go.ModalResult := mrOk;
    Go.Default := True;
    Stop := TNewButton.Create(Form);
    Stop.Parent := Form;
    Stop.Caption := SetupMessage(msgButtonCancel);
    Stop.ModalResult := mrCancel;
    Stop.Cancel := True;
    W := Form.CalculateButtonWidth([Go.Caption, Stop.Caption]);
    Go.SetBounds(Form.ClientWidth - ScaleX(26) - 2 * W, Y + ScaleY(20), W, ScaleY(23));
    Stop.SetBounds(Form.ClientWidth - ScaleX(20) - W, Go.Top, W, ScaleY(23));
    Form.ClientHeight := Go.Top + Go.Height + ScaleY(14);
    Form.ActiveControl := KeepChoice;
    Form.FlipAndCenterIfNeeded(False, nil, False);
    if Form.ShowModal <> mrOk then
      Abort;
    RemoveData := EraseChoice.Checked;
    RemoveOld := RemoveData and (OldCheck <> nil) and OldCheck.Checked;
  finally
    OldCheck := nil;
    Form.Free;
  end;
end;

// 예전 이름으로 쓰던 것을 지운다. 옛 앱이 쓰고 있거나 연결이면 그대로 둔다.
function RemoveOldSettings: Boolean;
begin
  Result := not IsLink(OldDataDir) and (WriteError(OldDataDir + '\app.lock') <> ERROR_SHARING_VIOLATION) and RemoveSettings(OldDataDir);
end;

// 제거를 마친 뒤, 사용자의 것이어서 남긴 파일이 있을 때만 어디에 있는지 알린다.
procedure TellLeft;
var
  Folders: String;
begin
  if HasFiles(AppDir) and (Pos(#10 + AppDir + #13, ToldLeft + #13) = 0) then
    Folders := #13#10 + AppDir;
  if RemoveData and not IsLink(DataDir) and HasFiles(DataDir) and (Pos(#10 + DataDir + #13, ToldLeft + #13) = 0) then
    Folders := Folders + #13#10 + DataDir;
  if RemoveOld and not IsLink(OldDataDir) and HasFiles(OldDataDir) and (Pos(#10 + OldDataDir + #13, ToldLeft + #13) = 0) then
    Folders := Folders + #13#10 + OldDataDir;
  if Folders = '' then
    Exit;
  Log('남긴 파일이 있음:' + Folders);
  if not UninstallSilent then
    TaskDialogMsgBox('남겨 둔 파일이 있습니다', '직접 넣었거나 내용을 바꾼 파일은 지우지 않았습니다. 필요 없으면 아래 폴더를 열어 확인한 뒤 직접 지우세요.'#13#10 + Folders,
      mbInformation, MB_OK, ['확인'], 0);
end;

const
  RemoveReason = '제거하려면 {#AppName}을 닫아야 합니다.';

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Paths, Sums, Exe, ExeSum: TStringList;
  Version, Left: String;
  Clean: Boolean;
  I: Integer;
begin
  if CurUninstallStep = usAppMutexCheck then begin
    if not EnsureClosed(RemoveReason, UninstallSilent) then
      Abort;
    AskAboutData;
    // 묻는 동안 앱을 켰을 수 있다.
    if not CloseAndHold(RemoveReason, UninstallSilent) then
      Abort;
  end else if CurUninstallStep = usUninstall then begin
    RemoveStartup;
    // 끊긴 설치가 남긴 것도 함께 지운다. 바꾸던 중이었다면 먼저 되돌려야 사용자 파일을 가려낼 수 있다.
    Updating := True;
    Clean := CleanInterrupted and not HasMark(AppDir);
    if Holding = 0 then
      Hold(AppDir + '\{#AppExe}');     // 되돌리면서 놓았다
    CleanUninstaller;
    Clean := RemoveDownloads and Clean;
    Paths := TStringList.Create;
    Sums := TStringList.Create;
    try
      if ReadList(AppDir + '\{#ListFile}', Paths, Sums, Version) then begin
        // 실행 파일부터 지워 그 뒤로는 켤 수 없게 한다.
        LetGo;
        Exe := TStringList.Create;
        ExeSum := TStringList.Create;
        I := Paths.IndexOf('{#AppExe}');
        if I >= 0 then begin
          Exe.Add(Paths[I]);
          ExeSum.Add(Sums[I]);
          Clean := DeleteIntact(AppDir, Exe, ExeSum) and Clean;     // 표: 설치한 앱 파일
        end;
        Exe.Free;
        ExeSum.Free;
        Clean := DeleteOnly(AppDir, '{#RuntimeFolder}', RuntimeCopies) and Clean;     // 표: 런타임 사본
        Clean := DeleteIntact(AppDir, Paths, Sums) and Clean;     // 표: 설치한 앱 파일
      end else begin
        // 앱을 손으로 지운 뒤다. 제거 프로그램 말고 남은 것이 있으면 알린다.
        ScanUnits(Paths, AppDir);
        Clean := Clean and (Paths.Count <= 1);
      end;
    finally
      Paths.Free;
      Sums.Free;
    end;
    // 못 지운 것이 있으면 목록도 남긴다. 그래야 다음 설치나 제거가 우리 파일인 것을 안다.
    if Clean then
      DeleteOne(AppDir, '{#ListFile}')     // 표: 설치 목록
    else
      Left := #13#10 + AppDir;
    if RemoveData and IsLink(DataDir) then
      TellLinkedSettings
    else if RemoveData and not RemoveSettings(DataDir) then
      Left := Left + #13#10 + DataDir;
    if RemoveOld and not RemoveOldSettings then     // 표: 예전 이름의 설정과 색인
      Left := Left + #13#10 + OldDataDir;
    ToldLeft := Left;
    if Left <> '' then
      Tell('지우지 못한 파일이 있습니다', '다른 프로그램이 쓰고 있거나 무엇인지 알 수 없는 파일이 남았습니다. ' +
        'Windows를 다시 시작한 뒤 아래 폴더를 열어 필요 없는 것을 직접 지우세요.'#13#10 + Left);
  end else if CurUninstallStep = usPostUninstall then begin
    // Inno는 제거 프로그램 자신을 3초쯤만 지워 본다. PC가 바쁘거나 백신이 검사하는 동안에는 모자라서 15초까지 더 해 본다.
    for I := 1 to 60 do begin
      if not FileExists(ExpandConstant('{uninstallexe}')) or DeleteFile(ExpandConstant('{uninstallexe}')) then     // 표: 제거 프로그램 자신
        Break;
      Wait(I, ExpandConstant('{uninstallexe}'));
    end;
    WaitOver;
    RemoveEmpty(AppDir + '\uninstall');
    RemoveEmpty(AppDir);
    TellLeft;
  end;
end;

// 권한을 높여 설치하면 Inno가 그것을 적어 두고, 제거할 때도 권한을 묻는다. 다른 관리자 계정의 권한이면 그 계정에 설치된다.
function InitializeSetup: Boolean;
#ifdef Testing
var
  Target, Answer: String;
#endif
begin
  // 첫 단추가 기본이다. Enter를 눌러 지나치면 그만두게 한다.
  Result := not IsAdmin or WizardSilent or (SuppressibleTaskDialogMsgBox('관리자 권한으로 실행했습니다',
    '[취소]를 누른 뒤 설치 파일을 두 번 눌러 그냥 실행하세요.'#13#10#13#10 +
    '이대로 설치하면 제거할 때 Windows가 권한을 묻습니다. 다른 계정의 관리자 암호를 넣었다면 지금 쓰는 계정이 아니라 그 계정에 설치됩니다.',
    mbInformation, MB_YESNO, ['취소', '이대로 설치'], 0, IDYES) = IDNO);
#ifdef Testing
  // /TESTSIGNATURE=파일이면 런타임 파일을 확인한 결과만 적고 끝낸다.
  Target := ExpandConstant('{param:testsignature|}');
  if Target <> '' then begin
    Result := False;
    Answer := 'rejected';
    if RuntimeFileTrusted(Target) then
      Answer := 'trusted';
    SaveStringToFile(ExpandConstant('{param:testanswer|}'), Answer, False);
  end;
#endif
end;
