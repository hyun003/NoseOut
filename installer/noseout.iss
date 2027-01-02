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
; 설치 프로그램이 .setup에서 만든 파일의 기록. 여기 적힌 그 파일만 지운다.
#define RecordFile "files.txt"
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
; 이 창이 닫힌 뒤에 되돌린다(DeinitializeSetup). 다 되돌리지 못하면 그때 따로 알린다.
SetupAborted=설치를 마치지 못했습니다.%n%n[확인]을 누르면 바꾼 것을 되돌립니다. 되돌리지 못한 것이 있으면 이어서 알립니다.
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
#define PackFlags "Flags: ignoreversion touch uninsneveruninstall; Check: Always; BeforeInstall: Unpacking; AfterInstall: Unpacked"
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
  #define UninstallerSeconds 15
  CloseSeconds = 4;
#else
  #define WaitSeconds 15
  #define UninstallerSeconds 15
  CloseSeconds = 20;
#endif
  RetrySeconds = {#WaitSeconds};       // 한 단계에서 다른 프로그램이 붙든 파일을 기다리는 시간을 모두 합친 것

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
  Patience: Integer;          // 이 단계에서 더 기다릴 수 있는 시간(1000분의 1초, Allow)
  Waits: Integer;             // 지금 파일을 몇 번 기다렸는가
  WaitedFor: String;          // 화면에 적은, 기다리는 파일
  Waiting: Boolean;           // 기다리는 까닭을 보이는 중인가(Wait)
  StatusBefore: String;       // 그 전에 보이던 글
  Gathered: Boolean;          // 제자리에 둘 수 없어 '이전 파일'에 모은 것이 있는가
  Recording: Boolean;         // .setup의 기록을 적을 수 있는가(StartRecord)
  Unrecorded: Boolean;        // 끊긴 설치가 기록을 남기지 않았다(기록하지 않던 예전 설치 프로그램)
  Interrupted: Boolean;       // 끊긴 설치가 남아 있었는가
  Cleaned: Boolean;           // 제거하기 전에 끊긴 설치를 다 정리했는가
  UninstallerMark: String;    // 지금 실행한 제거 프로그램 파일
  WaitedFile: TNewStaticText; // 제거 화면에서 기다리는 파일을 보이는 자리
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
function GetFileInformationByHandle(Handle: THandle; Info: INT_PTR): BOOL;
external 'GetFileInformationByHandle@kernel32.dll stdcall';
function SetFileInformationByHandle(Handle: THandle; Kind: Integer; Info: INT_PTR; Size: DWORD): BOOL;
external 'SetFileInformationByHandle@kernel32.dll stdcall';
function SetFilePointerEx(Handle: THandle; Distance: Int64; Moved: INT_PTR; From: DWORD): BOOL;
external 'SetFilePointerEx@kernel32.dll stdcall';
function ReadFile(Handle: THandle; Buffer: INT_PTR; Bytes: DWORD; var Used: DWORD; Overlapped: INT_PTR): BOOL;
external 'ReadFile@kernel32.dll stdcall';
function BCryptHash(Algorithm, Secret: INT_PTR; SecretSize: ULONG; Input: INT_PTR; InputSize: ULONG; Output: INT_PTR; OutputSize: ULONG): LONG;
external 'BCryptHash@bcrypt.dll stdcall delayload';
function GetTickCount: DWORD;
external 'GetTickCount@kernel32.dll stdcall';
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

// Part가 Text의 몇째 글자부터 나오는가. Pos에 글을 바로 적으면 한글을 바이트로 세어, 한글 뒤의 자리가 어긋난다.
function Where(const Part, Text: String): Integer;
begin
  Result := Pos(Part, Text);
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

procedure ShowFile(const FileName: String);
begin
  if IsUninstaller then
    WaitedFile.Caption := FileName
  else if WizardForm.CurPageID = WaitPage.ID then
    WaitPage.Msg2Label.Caption := FileName
  else
    WizardForm.FilenameLabel.Caption := FileName;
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
  end else begin
    Gauge := WizardForm.ProgressGauge;
    Line := WizardForm.StatusLabel;
    WizardForm.FilenameLabel.Visible := Endless;
  end;
  ShowFile(FileName);
  StatusBefore := Line.Caption;
  Line.Caption := Text;
  if Endless then
    Gauge.Style := npbstMarquee
  else if IsUninstaller or (WizardForm.CurPageID <> WaitPage.ID) then
    Gauge.Style := npbstNormal;
end;

// 이 단계에서 잠긴 파일을 기다릴 수 있는 시간을 새로 정한다. 파일마다가 아니라 그 단계에서 기다린 시간을 모두 합친 것이다.
procedure Allow(const Seconds: Integer);
begin
  Patience := Seconds * 1000;
end;

// 다른 프로그램이 붙들고 있는 파일을 다시 해 보기 전에 쉰다. 기다릴 시간을 다 썼으면 쉬지 않고 False를 돌려준다.
// 백신은 대개 1초 안에 놓으므로 그보다 길어질 때만 까닭을 보인다.
function Wait(const FileName: String): Boolean;
var
  Before: DWORD;
  Spent: Integer;
begin
  Result := Patience > 0;
  if not Result then
    Exit;
  Waits := Waits + 1;
  if (Waits >= 4) and (WaitedFor <> FileName) then begin
    Log('다른 프로그램이 쓰고 있어 기다림: ' + FileName);
    // 제거할 때는 지우는 동안에만 진행 화면이 있다. 없을 때 쓰면 오류 창이 뜬다
    if Waiting then
      ShowFile(FileName)
    else if not IsUninstaller or (WaitedFile <> nil) then begin
      ShowStatus('다른 프로그램이 쓰고 있는 파일을 기다리는 중... (모두 합쳐 {#WaitSeconds}초까지)', FileName, True);
      Waiting := True;
    end;
    WaitedFor := FileName;
  end;
  Before := GetTickCount;
  Breathe(250);
  Spent := GetTickCount - Before;
  if Spent < 250 then
    Spent := 250;
  Patience := Patience - Spent;
end;

procedure WaitOver;
begin
  if Waiting then
    ShowStatus(StatusBefore, '', False);
  Waiting := False;
  Waits := 0;
  WaitedFor := '';
end;

// ---------------------------------------------------------------- 어느 파일인가

// 연 파일의 번호와 만든 시각(16진수 32자). 이름이 같아도 이것이 다르면 다른 파일이다. 앱이 받는 임시 폴더의 기록(stash.py)과 같은 모양이다.
// Full이면 고친 시각과 크기도 붙인다: 같은 파일이라도 그사이 내용이 바뀌었는지까지 본다. 폴더나 링크, 알 수 없는 것이면 ''이다.
function KeyOf(const Handle: THandle; const Full: Boolean): String;
var
  Info: INT_PTR;
  Number, Created, Written, Size: INT_PTR;
  Low, Attributes, Tag: DWORD;
  Known: Boolean;
begin
  Result := '';
  Info := LocalAlloc($40, 64);
  try
    Tag := 0;
    Known := GetFileInformationByHandleEx(Handle, 9, Info, 8);              // FILE_ATTRIBUTE_TAG_INFO
    if Known then begin
      GetDWORD(Attributes, Info, 4);
      if (Attributes and $400) <> 0 then
        GetDWORD(Tag, Info + 4, 4);
      Known := ((Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0) and ((Tag and $20000000) = 0);
    end;
    if not Known then
      Exit;
    if GetFileInformationByHandleEx(Handle, 18, Info, 24) then               // FILE_ID_INFO: 드라이브, 번호 128비트
      GetPointer(Number, Info + 8, 8)
    else if GetFileInformationByHandle(Handle, Info) then begin              // exFAT에는 위의 것이 없다
      GetDWORD(Low, Info + 48, 4);
      PutDWORD(Info + 56, Low, 4);
      GetDWORD(Low, Info + 44, 4);
      PutDWORD(Info + 60, Low, 4);
      GetPointer(Number, Info + 56, 8);
    end else
      Exit;
    if not GetFileInformationByHandleEx(Handle, 0, Info, 40) then            // FILE_BASIC_INFO: 만든, 읽은, 고친, 바뀐 시각, 속성
      Exit;
    GetPointer(Created, Info, 8);
    GetPointer(Written, Info + 16, 8);
    if not GetFileInformationByHandleEx(Handle, 1, Info, 24) then            // FILE_STANDARD_INFO: 차지한 크기, 크기
      Exit;
    GetPointer(Size, Info + 8, 8);
    Result := Format('%.16x%.16x', [Number, Created]);
    if Full then
      Result := Result + Format('.%.16x.%x', [Written, Size]);
  finally
    LocalFree(Info);
  end;
end;

function MarkOf(const Path: String): String;
var
  Handle: THandle;
begin
  Result := '';
  Handle := CreateFile(Path, $80, 7, 0, 3, $02200000, 0);     // 속성 읽기. 다른 프로그램이 혼자 쓰고 있어도 열린다. 링크는 링크 자체를 연다
  if Handle = THandle(-1) then
    Exit;
  Result := KeyOf(Handle, True);
  CloseHandle(Handle);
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
  I: Integer;
begin
  Result := False;
  Version := '';
  Paths.Clear;
  Sums.Clear;
  // 백신 등이 잠깐 붙들고 있으면 기다린다. 목록이 없는 것으로 잘못 보면 안 된다.
  while not LoadStringsFromFile(FileName, Lines) do
    if not FileExists(FileName) or not Wait(FileName) then begin
      WaitOver;
      Exit;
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
// "begins|"로 시작하는 줄은 받을 파일의 처음 몇 바이트(16진수)이고 "folder|"로 시작하는 줄은 받을 때 쓰는 임시 폴더의 이름이다(ReadHeads).
procedure ReadParts(const Paths, Sums: TStringList);
begin
  Paths.Clear;
  Sums.Clear;
#define PartsFile FileOpen(PartsSource)
#define Part
#sub AddPart
  #define Part Trim(FileRead(PartsFile))
  #if (Part != "") && (Copy(Part, 1, 7) != "begins|") && (Copy(Part, 1, 7) != "folder|")
  AddFile('{#Part}', Paths, Sums);
  #endif
#endsub
#for {0; !FileEof(PartsFile); 0} AddPart
#expr FileClose(PartsFile)
end;

procedure ReadHeads(const Heads, Folders: TStringList);
begin
#define PartsFile FileOpen(PartsSource)
#sub AddHead
  #define Part Trim(FileRead(PartsFile))
  #if Copy(Part, 1, 7) == "begins|"
  Heads.Add('{#Copy(Part, 8)}');
  #elif Copy(Part, 1, 7) == "folder|"
  Folders.Add('{#Copy(Part, 8)}');
  #endif
#endsub
#for {0; !FileEof(PartsFile); 0} AddHead
#expr FileClose(PartsFile)
end;

// Mark(MarkOf, KeyOf)의 크기가 목록의 한 줄 Sum과 같은가. 잡아 둔 실행 파일은 FileSize64로 크기를 알 수 없다.
function SameSize(const Mark, Sum: String): Boolean;
begin
  Result := Copy(Mark, 51, 16) = Format('%x', [StrToInt64Def(Copy(Sum, 1, Pos('|', Sum) - 1), -1)]);
end;

// 파일이 설치한(받은) 그대로인가. Sum은 "크기|SHA-256"이고, 설치한 파일이면 뒤에 "|목록 파일의 고친 시각"이 붙는다.
// 크기와 고친 시각이 그대로면 바뀌지 않은 것이다. 시각이 다르면 내용을 확인한다. 끝내 읽지 못하면 Unread가 True다.
function IsIntact(const FileName, Sum: String; var Unread: Boolean): Boolean;
var
  Size: Int64;
  Digest: String;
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
  repeat
    Unread := False;
    try
      Result := GetSHA256OfFile(FileName) = Copy(Digest, 1, 64);
    except
      Unread := True;
      Log('읽지 못함: ' + GetExceptionMessage);
    end;
  until not Unread or not Wait(FileName);
  WaitOver;
end;

// 한 번에 옮기는 단위. models와 vendor에는 나중에 받은 부품이 함께 있으므로 그 아래에서 나눈다.
function UnitOf(const Path: String): String;
var
  P: Integer;
  First, Rest: String;
begin
  Result := Path;
  P := Where('\', Path);
  if P = 0 then
    Exit;
  First := Copy(Path, 1, P - 1);
  Rest := Copy(Path, P + 1, Length(Path));
  if (CompareText(First, 'models') = 0) or (CompareText(First, 'vendor') = 0) then begin
    P := Where('\', Rest);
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
// 이미 켜진 앱이 있어도 열리므로, 켜졌는지는 연 뒤에 확인한다(CloseAndHold). 끝내 열지 못하면 False다. 없는 파일이면 잡을 것이 없으므로 True다.
function Hold(const FileName: String): Boolean;
var
  Handle: THandle;
  Error: Integer;
begin
  LetGo;
  repeat
    Handle := CreateFile(FileName, $80010000, 4, 0, 3, 0, 0);     // 읽기와 지우기, 지우기와 이름 바꾸기만 공유, OPEN_EXISTING
    Error := DLLGetLastError;
  until (Handle <> THandle(-1)) or (Error = 2) or (Error = 3) or not Wait(FileName);
  WaitOver;
  Result := (Handle <> THandle(-1)) or (Error = 2) or (Error = 3);
  if Handle <> THandle(-1) then
    Holding := Handle;
  if not Result then
    Log(Format('실행 파일을 잡아 두지 못함(%d): %s', [Error, FileName]));
end;

// 잡아 둔 실행 파일의 SHA-256. 다른 이름으로 다시 열 수 없으므로 잡은 그대로 읽는다.
function HeldSHA256: String;
var
  Info, Data, Digest: INT_PTR;
  Size: INT_PTR;
  Whole, At, Used, Part: DWORD;
  I: Integer;
begin
  Result := '';
  Info := LocalAlloc($40, 64);
  Data := 0;
  try
    if not GetFileInformationByHandleEx(Holding, 1, Info, 24) then
      Exit;
    GetPointer(Size, Info + 8, 8);
    if Size > 268435456 then
      Exit;
    GetDWORD(Whole, Info + 8, 4);
    Data := LocalAlloc(0, Size + 1);
    SetFilePointerEx(Holding, 0, 0, 0);
    At := 0;
    while At < Whole do begin
      Used := 0;
      if not ReadFile(Holding, Data + At, Whole - At, Used, 0) then
        Exit;
      if Used = 0 then
        Exit;
      At := At + Used;
    end;
    Digest := Info;
    if BCryptHash($41, 0, 0, Data, Whole, Digest, 32) <> 0 then     // BCRYPT_SHA256_ALG_HANDLE
      Exit;
    for I := 0 to 7 do begin
      GetDWORD(Part, Digest + I * 4, 4);
      Result := Result + Format('%.2x%.2x%.2x%.2x', [Integer(Part and $FF), Integer((Part shr 8) and $FF), Integer((Part shr 16) and $FF),
        Integer((Part shr 24) and $FF)]);
    end;
    Result := Lowercase(Result);
  finally
    LocalFree(Info);
    if Data <> 0 then
      LocalFree(Data);
  end;
end;

function Move(const Source, Target: String): Boolean;
begin
  ForceDirectories(ExtractFileDir(Target));
  // 백신이나 탐색기가 잠깐 열어 둔 파일은 조금 기다리면 풀린다. 이름이 이미 있으면 옮겨지지 않는다.
  repeat
    Result := RenameFile(Source, Target);
  until Result or not Wait(Source);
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

// 연 파일을 지운다. 읽기 전용이어도 지운다. 이름이 아니라 연 그 파일이 지워지므로, 확인한 뒤에 이름이 바뀌어도 다른 파일은 지워지지 않는다.
function Discard(const Handle: THandle): Boolean;
var
  Info: INT_PTR;
  Value: DWORD;
begin
  Info := LocalAlloc($40, 64);
  Value := $13;                                                    // 지우기, 이름부터 바로 없애기, 읽기 전용 무시
  PutDWORD(Info, Value, 4);
  Result := SetFileInformationByHandle(Handle, 21, Info, 4);       // FileDispositionInfoEx
  if not Result then begin                                         // NTFS가 아니면 위의 것이 없다
    Value := 0;
    PutDWORD(Info, Value, 4);
    Value := $80;
    PutDWORD(Info + 32, Value, 4);
    SetFileInformationByHandle(Handle, 0, Info, 40);               // FileBasicInfo: 읽기 전용 표시를 푼다
    Value := 1;
    PutDWORD(Info, Value, 4);
    Result := SetFileInformationByHandle(Handle, 4, Info, 1);      // FileDispositionInfo
  end;
  LocalFree(Info);
end;

// Path가 Mark를 잰 그 파일일 때만 지운다. Mark는 MarkOf가 준 것(내용이 바뀌었는지까지 봄)이나 앞의 32자만(기록에 적힌 것)이다.
// 지웠거나, 없거나, 그사이 다른 파일이 되어 남겼으면 True다. 쓰는 중이라 못 지웠을 때만 False다.
function DeleteMarked(const Path, Mark: String): Boolean;
var
  Handle: THandle;
  Error: Integer;
begin
  Handle := CreateFile(Path, $00010180, 7, 0, 3, $02200000, 0);     // 지우기, 속성 읽기와 쓰기, 모든 공유, OPEN_EXISTING, 링크 자체
  if Handle = THandle(-1) then begin
    Error := DLLGetLastError;
    Result := (Error = 2) or (Error = 3);
    Exit;
  end;
  if (Mark = '') or (KeyOf(Handle, Length(Mark) > 32) <> Mark) then begin
    Log('그사이 다른 파일이 되어 남김: ' + Path);
    Result := True;
  end else
    Result := Discard(Handle);
  CloseHandle(Handle);
end;

// 이름이 틀과 꼭 맞는가. 틀에서 <h32>는 16진수 32자, <r8>은 a-z0-9_ 8자, <a15>는 A-Za-z0-9 15자, <u10>은 A-Z0-9 10자, <d6>은 숫자 6자 이상이다.
// Windows의 *와 ?는 짧은 이름(8.3)이나 없는 글자와도 맞으므로 파일을 고르는 데 쓰지 않는다.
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
    else if Kind = 'a' then
      Allowed := '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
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

// 파일이 있던 폴더를 아래에서부터 비어 있을 때만 지운다.
procedure RemoveEmptyParents(const Root, Path: String);
var
  Folder: String;
begin
  if (Pos('..\', Path) = 1) or BehindLink(Root, Path) then
    Exit;
  Folder := ExtractFileDir(Path);
  while Folder <> '' do begin
    if DirExists(Root + '\' + Folder) and not RemoveEmpty(Root + '\' + Folder) then
      Break;
    Folder := ExtractFileDir(Folder);
  end;
end;

// Paths를 지운다. Marks는 지우기로 정할 때 잰 것이다. 방금 닫은 앱의 DLL은 백신이나 Windows가 잠깐 더 붙들고 있을 수 있어 조금 기다리며
// 다시 지우는데, 그때는 못 지운 파일만 다시 본다. 이미 지운 자리에 그사이 생긴 파일은 다른 파일이다.
function DeleteFiles(const Root: String; const Paths, Marks: TStringList): Boolean;
var
  Names, Keys: TStringList;
  I: Integer;
  First: Boolean;
begin
  Names := TStringList.Create;
  Keys := TStringList.Create;
  try
    Names.Assign(Paths);
    Keys.Assign(Marks);
    First := True;
    repeat
      I := 0;
      while I < Names.Count do
        if DeleteMarked(Root + '\' + Names[I], Keys[I]) then begin
          Names.Delete(I);
          Keys.Delete(I);
        end else
          I := I + 1;
      Result := Names.Count = 0;
      if First and not Result then
        Log('아직 지우지 못함: ' + Root + '\' + Names[0]);
      First := False;
      if Result then
        Break;
    until not Wait(Root + '\' + Names[0]);
    WaitOver;
  finally
    Names.Free;
    Keys.Free;
  end;
  for I := 0 to Paths.Count - 1 do
    RemoveEmptyParents(Root, Paths[I]);
end;

// 함께 있어야 쓸 수 있는 파일들(색인과 딸린 파일)을 지운다. 모두 혼자 열 수 있을 때만 모두 지우고, 하나라도 다른 프로그램이 쓰고 있으면
// 하나도 지우지 않고 False를 돌려준다. 하나라도 그사이 바뀌었으면 모두 남긴다.
function DeleteTogether(const Root: String; const Paths, Marks: TStringList): Boolean;
var
  Handles: TStringList;
  Handle: THandle;
  I, Error: Integer;
  Busy, Same: Boolean;
  Name: String;
begin
  Handles := TStringList.Create;
  try
    repeat
      Handles.Clear;
      Busy := False;
      Same := True;
      for I := 0 to Paths.Count - 1 do begin
        if Busy then
          Break;
        Handle := CreateFile(Root + '\' + Paths[I], $80010180, 0, 0, 3, $02200000, 0);     // 읽기, 지우기, 속성, 공유 없음, 링크 자체
        Error := DLLGetLastError;
        if Handle <> THandle(-1) then begin
          Handles.Add(IntToStr(Handle));
          Same := Same and (KeyOf(Handle, True) = Marks[I]);
        end else if (Error <> 2) and (Error <> 3) then begin
          Busy := True;
          Name := Root + '\' + Paths[I];
        end;
      end;
      Result := not Busy;
      for I := 0 to Handles.Count - 1 do begin
        if not Busy and Same then
          Result := Discard(StrToInt64(Handles[I])) and Result;
        CloseHandle(StrToInt64(Handles[I]));
      end;
    until Result or not Busy or not Wait(Name);
    WaitOver;
    if not Result then
      Log('쓰고 있어 함께 남김: ' + Root + '\' + Paths.CommaText)
    else if not Same then
      Log('그사이 바뀌어 함께 남김: ' + Root + '\' + Paths.CommaText);
  finally
    Handles.Free;
  end;
  for I := 0 to Paths.Count - 1 do
    RemoveEmptyParents(Root, Paths[I]);
end;

// 확인을 마친 파일 하나
function DeleteOne(const Root, Path, Mark: String): Boolean;
var
  Paths, Marks: TStringList;
begin
  Paths := TStringList.Create;
  Marks := TStringList.Create;
  Paths.Add(Path);
  Marks.Add(Mark);
  Result := DeleteFiles(Root, Paths, Marks);
  Paths.Free;
  Marks.Free;
end;

// Names에서 Start로 시작하는 것만 지운다.
function DeleteRecorded(const Root, Start: String; const Names, Marks: TStringList): Boolean;
var
  Paths, Keys: TStringList;
  I: Integer;
begin
  Paths := TStringList.Create;
  Keys := TStringList.Create;
  try
    for I := 0 to Names.Count - 1 do
      if (Pos(Start, Names[I]) = 1) and FileExists(Root + '\' + Names[I]) and not BehindLink(Root, ExtractFileDir(Names[I])) then begin
        Paths.Add(Names[I]);
        Keys.Add(Marks[I]);
      end;
    Result := DeleteFiles(Root, Paths, Keys);
  finally
    Paths.Free;
    Keys.Free;
  end;
end;

const
  Uninstaller = 'unins<d3>.exe|unins<d3>.dat|unins<d3>.msg';

// 목록에 있고 내용도 그대로인 파일을 Mine에 더한다. 내용이 바뀐 파일은 사용자의 것으로 보고 남긴다. 읽지 못한 것이 있으면 False다.
function PickIntact(const Root: String; const Paths, Sums, Mine, Marks: TStringList): Boolean;
var
  Mark: String;
  Unread: Boolean;
  I: Integer;
begin
  Result := True;
  for I := 0 to Paths.Count - 1 do
    if FileExists(Root + '\' + Paths[I]) and not BehindLink(Root, Paths[I]) then begin
      Mark := MarkOf(Root + '\' + Paths[I]);          // 확인하기 전에 잰다. 그 뒤에 바뀌면 지우지 않는다
      if IsIntact(Root + '\' + Paths[I], Sums[I], Unread) then begin
        Mine.Add(Paths[I]);
        Marks.Add(Mark);
      end;
      Result := Result and not Unread;
    end;
end;

// ---------------------------------------------------------------- 파일의 머리로 앱이 만든 것인지 보기

// 파일의 Offset부터 Count바이트까지. 읽지 못하면 ''이다.
function Bytes(const FileName: String; const Offset: Int64; const Count: Integer): AnsiString;
var
  Stream: TFileStream;
begin
  Result := '';
  if not FileExists(FileName) then
    Exit;
  try
    Stream := TFileStream.Create(FileName, fmOpenRead or fmShareDenyNone);
    try
      Stream.Seek(Offset, soFromBeginning);
      SetLength(Result, Count);
      SetLength(Result, Stream.Read(Result, Count));
    finally
      Stream.Free;
    end;
  except
    Log('읽지 못함: ' + GetExceptionMessage);
    Result := '';
  end;
end;

function Starts(const Text, With_: AnsiString): Boolean;
begin
  Result := (Text <> '') and (Copy(Text, 1, Length(With_)) = With_);
end;

// 16진수로 적은 바이트로 시작하는가. $80이 넘는 글자는 글로 적으면 Windows의 문자표에 따라 바뀌므로 수로 견준다.
function StartsBytes(const Text: AnsiString; const Hex: String): Boolean;
var
  I: Integer;
begin
  Result := Length(Text) >= Length(Hex) div 2;
  for I := 1 to Length(Hex) div 2 do
    Result := Result and (Ord(Text[I]) = StrToInt('$' + Copy(Hex, I * 2 - 1, 2)));
end;

// 앞의 큰 자리부터 적힌 수(SQLite의 모양). At은 1부터 센다.
function Big(const Text: AnsiString; const At, Count: Integer): Int64;
var
  I: Integer;
begin
  Result := 0;
  for I := At to At + Count - 1 do
    if I <= Length(Text) then
      Result := Result * 256 + Ord(Text[I]);
end;

// SQLite 파일이면 표를 만든 글이 적힌 쪽들. 첫 쪽에 있거나, 많으면 첫 쪽이 가리키는 쪽들에 있다.
function Tables(const FileName: String): AnsiString;
var
  Head: AnsiString;
  Size, I: Integer;
begin
  Result := '';
  Head := Bytes(FileName, 0, 65536);
  if Pos('SQLite format 3'#0, Head) <> 1 then
    Exit;
  Size := Big(Head, 17, 2);
  if Size = 1 then
    Size := 65536;
  Head := Copy(Head, 1, Size);
  Result := Head;
  if (Length(Head) < 120) or (Ord(Head[101]) <> 5) then
    Exit;
  Result := Result + Bytes(FileName, (Big(Head, 109, 4) - 1) * Size, Size);
  for I := 0 to Big(Head, 104, 2) - 1 do
    if I < 64 then
      Result := Result + Bytes(FileName, (Big(Head, Big(Head, 113 + I * 2, 2) + 1, 4) - 1) * Size, Size);
end;

// 파일 속성에 적힌 글(제품 이름 등)
function VersionText(const FileName, Name: String): String;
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
        if VerQueryValue(Info, Table + Name, Value, Size) then begin
          SetLength(Result, Size);
          GetText(Result, Value, Size);
          Result := Copy(Result, 1, Size - 1);
        end;
      end;
  finally
    LocalFree(Info);
  end;
end;

const
  RuntimeCopies = 'msvcp140-<h32>.dll|msvcp140-<h32>.dll.<d1>-<h8>.tmp';

// 앱이 만든 런타임 사본인가(runtime_setup.py). 이름이 맞고, 내용이 Microsoft의 msvcp140.dll이거나 그것을 쓰다 만 것이다.
function IsRuntimeCopy(const Folder, Name: String): Boolean;
var
  Path, Head: String;
begin
  Path := Folder + '\' + Name;
  Result := FitsAny(Name, RuntimeCopies) and not IsLink(Path);
  if not Result then
    Exit;
  Result := CompareText(Trim(VersionText(Path, 'OriginalFilename')), 'msvcp140.dll') = 0;
  if not Result and FitsAny(Name, 'msvcp140-<h32>.dll.<d1>-<h8>.tmp') then begin
    Head := Bytes(Path, 0, 4096);
    Result := (Head <> '') and (Pos(Head, Bytes(ExpandConstant('{sys}\msvcp140.dll'), 0, 4096)) = 1);
  end;
end;

// Root\Folder에 있는 런타임 사본
procedure PickRuntimeCopies(const Root, Folder: String; const Paths, Marks: TStringList);
var
  Find: TFindRec;
  Mark: String;
begin
  if BehindLink(Root, Folder) or not FindFirst(Root + '\' + Folder + '\*', Find) then
    Exit;
  try
    repeat
      if (Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then begin
        Mark := MarkOf(Root + '\' + Folder + '\' + Find.Name);
        if IsRuntimeCopy(Root + '\' + Folder, Find.Name) then begin
          Paths.Add(Folder + '\' + Find.Name);
          Marks.Add(Mark);
        end;
      end;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// ---------------------------------------------------------------- 만든 파일의 기록

// 첫 줄은 "종류|..."이고 나머지는 "이름|번호와 시각"이다. 기록 자신도 적혀 있어, 통째로 복사해 온 기록은 번호가 달라 쓰지 않는다.
// 앱이 받는 임시 폴더의 기록(src\noseout\stash.py)과 설치할 때 푼 파일의 기록(.setup)이 같은 모양이다.
// Pending은 풀기 시작했다고 적고 끝내지 못한 마지막 파일의 폴더다(Unpacking).
function ReadRecord(const Folder, Name, Kind: String; const Names, Marks: TStringList; var Pending: String): Boolean;
var
  Lines: TArrayOfString;
  Path, Mark, Rest: String;
  I, P: Integer;
begin
  Result := False;
  Pending := #0;
  Names.Clear;
  Marks.Clear;
  Mark := Copy(MarkOf(Folder + '\' + Name), 1, 32);
  if (Mark = '') or not LoadStringsFromFile(Folder + '\' + Name, Lines) or (GetArrayLength(Lines) < 2) or (Pos(Kind + '|', Lines[0]) <> 1) then
    Exit;
  for I := 1 to GetArrayLength(Lines) - 1 do begin
    P := Where('|', Lines[I]);
    Path := Copy(Lines[I], 1, P - 1);
    StringChangeEx(Path, '/', '\', True);
    Rest := Copy(Lines[I], P + 1, Length(Lines[I]));
    if Copy(Path, 1, 1) = '+' then begin
      Pending := ExtractFileDir(Copy(Path, 2, Length(Path)));
      Continue;
    end;
    // 폴더 밖은 앱이 다른 드라이브로 옮길 때 옮길 곳에 만든 임시 파일뿐이다
    if (Length(Rest) < 32) or (Path = '') or (Path[1] = '\') or (Pos(':', Path) > 0) or (Pos('\\', Path) > 0) or
       (Pos('\..\', Path + '\') > 0) or
       ((Pos('..\', Path) = 1) and (Copy(Path, Length(Path) - 12, 13) <> '.noseout-part')) then
      Continue;
    Pending := #0;
    Result := Result or ((Path = Name) and (Copy(Rest, 1, 32) = Mark));
    Names.Add(Path);
    Marks.Add(Rest);
  end;
  if not Result then begin
    Log('이 폴더에서 만든 기록이 아님: ' + Folder + '\' + Name);
    Names.Clear;
    Marks.Clear;
  end;
end;

// 설치를 시작했다는 표식. 내용까지 같아야 한다. 아니면 우리가 만든 .setup이 아니므로 건드리지 않는다.
function HasMark(const Folder: String): Boolean;
var
  Text: AnsiString;
begin
  Result := not IsLink(Folder + '\.setup') and LoadStringFromLockedFile(Folder + '\.setup\{#MarkFile}', Text) and (Text = MarkText);
end;

// ---------------------------------------------------------------- 새 버전으로 바꾸기와 되돌리기

// .setup에서 쓰는 폴더: new(방금 푼 새 버전), old(옛 버전), trash\1, trash\2...(지울 옛 파일)
// .setup의 files.txt에는 푼 파일과 trash로 치운 파일을 적는다. new와 trash는 통째로 지우지 않고 여기 적힌 그 파일만 지운다.
const
  RecordKind = '{#AppName} setup';

procedure PutRecord(const Name, Mark: String);
begin
  if Recording then
    SaveStringsToUTF8FileWithoutBOM(Staging('{#RecordFile}'), [Name + '|' + Mark], True);
end;

// 기록을 새로 만들거나 이어서 쓴다. 우리 것이 아닌 파일이 그 이름을 차지했으면 False다.
function StartRecord: Boolean;
var
  Names, Marks: TStringList;
  Pending: String;
  Handle: THandle;
begin
  Names := TStringList.Create;
  Marks := TStringList.Create;
  try
    if not Exists(Staging('{#RecordFile}')) then begin
      Handle := CreateFile(Staging('{#RecordFile}'), $40000000, 1, 0, 1, $80, 0);     // 쓰기, CREATE_NEW: 있으면 실패한다
      if Handle <> THandle(-1) then
        CloseHandle(Handle);
      Recording := Handle <> THandle(-1);
      if Recording then begin
        SaveStringsToUTF8FileWithoutBOM(Staging('{#RecordFile}'), [RecordKind + '|{#AppVersion}'], True);
        PutRecord('{#RecordFile}', Copy(MarkOf(Staging('{#RecordFile}')), 1, 32));
      end;
    end else
      Recording := ReadRecord(AppDir + '\.setup', '{#RecordFile}', RecordKind, Names, Marks, Pending);
    Result := Recording;
  finally
    Names.Free;
    Marks.Free;
  end;
end;

// [Files]의 항목마다 풀기 전과 뒤에 불린다.
procedure Unpacking;
begin
  PutRecord('+' + Copy(CurrentFileName, Length('{app}\.setup\') + 1, 1000), '');
end;

procedure Unpacked;
var
  Name: String;
begin
  Name := Copy(CurrentFileName, Length('{app}\.setup\') + 1, 1000);
  PutRecord(Name, MarkOf(Staging(Name)));
end;

function NewTrash: String;
var
  I: Integer;
begin
  I := 1;
  while Exists(Staging('trash\' + IntToStr(I))) do
    I := I + 1;
  Result := 'trash\' + IntToStr(I);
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
  Tries := 0;
  repeat
    Tries := Tries + 1;
    ForceDirectories(ExtractFileDir(Target));
    Result := RenameFile(Source, FreeName(Target));
    if not Result and ((Tries > 3) or (Patience <= 0) or not DirExists(ExtractFileDir(Target))) and ForceDirectories(GatherFolder) then begin
      Result := RenameFile(Source, FreeName(GatherFolder + '\' + ExtractFileName(Source)));
      Gathered := Gathered or Result;
      RemoveEmpty(GatherFolder);
    end;
  until Result or not Wait(Source);
  WaitOver;
  if Result then begin
    Gathered := Gathered or (Pos(GatherFolder + '\', Target) = 1);
    Log('사용자 파일을 남김: ' + Target);
  end else
    Log('사용자 파일을 옮기지 못함: ' + Source);
end;

procedure TellGathered;
begin
  if Gathered then
    Tell('전에 있던 파일을 따로 모아 두었습니다', '어디에 두어야 할지 알 수 없는 파일을 지우지 않고 아래 폴더로 옮겼습니다. ' +
      '필요 없으면 지우세요.'#13#10#13#10 + GatherFolder);
  Gathered := False;
end;

// .setup\new나 .setup\old(Stage)에 있는 것을 하나씩 본다. 설치한 그대로인 우리 파일은 Trash로 치우고(Trash가 없으면 기록만 하고 그대로 두고),
// 나머지는 사용자가 넣거나 바꾸거나 연결한 것이므로 Home에 돌려놓는다. 이름이 겹치면 이름을 바꿔 남기고, 내용까지 같으면 하나만 둔다.
// 하나라도 옮기지 못하면 False를 돌려준다. 그때는 Stage를 지우면 안 된다.
function SortOut(const Stage, Folder, Home, Trash: String; const Paths, Sums: TStringList): Boolean;
var
  Find: TFindRec;
  Path, Mark: String;
  Unread: Boolean;
  I: Integer;
begin
  Result := True;
  if not FindFirst(Staging(Stage) + Folder + '\*', Find) then
    Exit;
  try
    repeat
      if (Find.Name = '.') or (Find.Name = '..') then
        Continue;
      Path := Folder + '\' + Find.Name;
      if CompareText(Path, '\{#ListFile}') = 0 then
        Continue;
      if IsFolder(Find, Staging(Stage) + Path) then begin
        Result := SortOut(Stage, Path, Home, Trash, Paths, Sums) and Result;
        RemoveEmpty(Staging(Stage) + Path);
        Continue;
      end;
      I := Paths.IndexOf(Copy(Path, 2, Length(Path)));
      Mark := MarkOf(Staging(Stage) + Path);
      if IsLink(Staging(Stage) + Path) then
        Result := GiveBack(Staging(Stage) + Path, Home + Path) and Result
      else if ((I >= 0) and IsIntact(Staging(Stage) + Path, Sums[I], Unread)) or
          ((CompareText(Folder, '\{#RuntimeFolder}') = 0) and IsRuntimeCopy(Staging(Stage) + Folder, Find.Name)) then begin
        if Trash <> '' then begin
          PutRecord(Trash + Path, Mark);          // 옮기다 꺼져도 무엇인지 알게 먼저 적는다. 이름을 바꿔도 번호와 시각은 그대로다
          Result := Move(Staging(Stage) + Path, Staging(Trash) + Path) and Result;
        end else
          PutRecord(Stage + Path, Mark);
      end else if SameFile(Staging(Stage) + Path, AppDir + Path) then
        Result := DeleteOne(Staging(Stage), Copy(Path, 2, Length(Path)), Mark) and Result     // 표: 이름이 겹친 사용자 파일
      else
        Result := GiveBack(Staging(Stage) + Path, Home + Path) and Result;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// .setup의 Folder에 남은 것 가운데 기록에 없는 것은 사용자의 것이므로 Home으로 돌려준다. 기록에 있는데 남은 것은 지금 지울 수 없는 것이다.
// Pending은 풀다가 꺼진 파일의 폴더다: Inno Setup이 그 폴더에 만든 임시 파일이 하나 남는다.
procedure GiveBackRest(const Folder, Home, Pending: String; const Known: TStringList);
var
  Find: TFindRec;
  Path, Mark: String;
begin
  if IsLink(Staging(Folder)) or not FindFirst(Staging(Folder) + '\*', Find) then
    Exit;
  try
    repeat
      if (Find.Name = '.') or (Find.Name = '..') then
        Continue;
      Path := Folder + '\' + Find.Name;
      if IsFolder(Find, Staging(Path)) then begin
        GiveBackRest(Path, Home + '\' + Find.Name, Pending, Known);
        RemoveEmpty(Staging(Path));
        Continue;
      end;
      Mark := MarkOf(Staging(Path));
      if (CompareText(Folder, Pending) = 0) and Fits(Find.Name, 'is-<u10>.tmp') and (Mark <> '') then
        DeleteOne(AppDir + '\.setup', Path, Mark)     // 표: 푼 새 버전과 치워 둔 옛 버전
      else if (Mark = '') or ((Known.IndexOf(Path + '|' + Mark) < 0) and (Known.IndexOf(Path + '|' + Copy(Mark, 1, 32)) < 0)) then
        GiveBack(Staging(Path), Home + '\' + Find.Name);
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// .setup을 치운다. 도중에 끊겨도 다음에 이어서 할 수 있게 old, new의 목록, new, 표식 순서로 지운다.
// old는 앞에서 하나씩 정리해 비어 있어야 한다. 남은 것이 있으면 지우지 않고 False를 돌려준다.
function ClearSetup: Boolean;
var
  Names, Marks, Known: TStringList;
  Pending, Home: String;
  Ours: Boolean;
  I: Integer;
begin
  RemoveEmpty(Staging('old\models'));
  RemoveEmpty(Staging('old\vendor'));
  RemoveEmpty(Staging('old'));
  Result := not DirExists(Staging('old'));
  if not Result then
    Exit;
  TestPoint('cleared-old');
  Names := TStringList.Create;
  Marks := TStringList.Create;
  Known := TStringList.Create;
  try
    Ours := ReadRecord(AppDir + '\.setup', '{#RecordFile}', RecordKind, Names, Marks, Pending);
    for I := 0 to Names.Count - 1 do
      Known.Add(Names[I] + '|' + Marks[I]);
    Known.Sorted := True;
    DeleteRecorded(AppDir + '\.setup', 'new\{#ListFile}', Names, Marks);     // 표: 푼 새 버전과 치워 둔 옛 버전
    TestPoint('cleared-list');
    DeleteRecorded(AppDir + '\.setup', 'new\', Names, Marks);     // 표: 푼 새 버전과 치워 둔 옛 버전
    Home := AppDir;
    if Unrecorded then          // 무엇인지 알 수 없는 새 버전의 파일이 섞이지 않게 한곳에 모은다
      Home := GatherFolder;
    GiveBackRest('new', Home, Pending, Known);
    RemoveEmpty(Staging('new'));
    Result := not Exists(Staging('new'));
    DeleteRecorded(AppDir + '\.setup', 'trash\', Names, Marks);     // 표: 푼 새 버전과 치워 둔 옛 버전
    GiveBackRest('trash', GatherFolder, Pending, Known);
    RemoveEmpty(Staging('trash'));
    // 아직 지울 수 없는 것이 trash에 있으면 기록, 표식과 함께 두고 다음에 지운다.
    if OnlyHas(AppDir + '\.setup', '{#MarkFile}|{#RecordFile}') then begin
      Recording := False;
      if Ours then
        DeleteRecorded(AppDir + '\.setup', '{#RecordFile}', Names, Marks)     // 표: 표식과 기록
      else if Exists(Staging('{#RecordFile}')) then
        GiveBack(Staging('{#RecordFile}'), GatherFolder + '\{#RecordFile}');
      if HasMark(AppDir) then
        DeleteOne(AppDir, '.setup\{#MarkFile}', MarkOf(Staging('{#MarkFile}')));     // 표: 표식과 기록
      RemoveEmpty(AppDir + '\.setup');
    end;
  finally
    Names.Free;
    Marks.Free;
    Known.Free;
  end;
end;

// 새 버전을 물리고 옛 버전을 제자리에 돌려놓는다. 도중에 끊긴 설치를 다음 실행에서 되돌릴 때도 쓴다.
// 옮긴 파일은 .setup\new에 남아 있지 않으므로, 지금 있는 파일만 보고도 어디까지 바꿨는지 알 수 있다.
// 돌려주는 값은 .setup까지 정리했는가이다.
function RollBack: Boolean;
var
  Paths, Sums, NewUnits, OldUnits, Saved: TStringList;
  Version, Name, Mark: String;
  I: Integer;
begin
  Result := True;
  Allow(RetrySeconds);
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
    end;
    Mark := MarkOf(Staging('new\{#ListFile}'));
    if ReadList(Staging('new\{#ListFile}'), Paths, Sums, Version) then
      AddUnits(NewUnits, Paths)
    else
      Mark := '';
    if DirExists(Staging('old')) then begin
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
    if Result and (Paths.Count > 0) then begin
      Result := SortOut('new', '', AppDir, '', Paths, Sums);
      if Mark <> '' then          // 기록을 남기지 않던 설치 프로그램이 끊긴 것이어도, 온전한 목록은 우리 것이다
        PutRecord('new\{#ListFile}', Mark);
    end;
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
  Version, Home, Mark: String;
  Known: Boolean;
begin
  Allow(RetrySeconds);
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  try
    if DirExists(Staging('old')) then begin
      Home := AppDir;
      Mark := MarkOf(Staging('old\{#ListFile}'));
      // 옛 버전의 목록이 없으면 무엇이 우리 것인지 알 수 없다. 지우지 않고 한곳에 모아 둔다. 온전하지 않은 목록도 지우지 않는다.
      Known := ReadList(Staging('old\{#ListFile}'), Paths, Sums, Version);
      if not Known then
        Home := GatherFolder;
      SortOut('old', '', Home, NewTrash, Paths, Sums);
      TestPoint('sorted-old');
      if OnlyHas(Staging('old'), '{#ListFile}') then
        if Known then
          DeleteOne(AppDir, '.setup\old\{#ListFile}', Mark)     // 표: 옛 버전의 목록
        else if Exists(Staging('old\{#ListFile}')) then
          GiveBack(Staging('old\{#ListFile}'), GatherFolder + '\{#ListFile}');
    end;
  finally
    Paths.Free;
    Sums.Free;
  end;
  Result := ClearSetup;
  TellGathered;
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

// 있는 파일을 덮어쓰지 않는다. 지난번 설치가 남긴 것(아직 못 지운 옛 버전)이 있으면 그 표식과 기록을 이어 쓴다.
function PutMark: Boolean;
var
  Handle: THandle;
begin
  Result := ForceDirectories(AppDir + '\.setup') and not Exists(Staging('new')) and not Exists(Staging('old'));
  if Result and not HasMark(AppDir) then begin
    Handle := CreateFile(Staging('{#MarkFile}'), $40000000, 1, 0, 1, $80, 0);     // 쓰기, CREATE_NEW: 있으면 실패한다
    Result := Handle <> THandle(-1);
    if Result then begin
      CloseHandle(Handle);
      Result := SaveStringToFile(Staging('{#MarkFile}'), MarkText, False);
    end;
  end;
  Result := Result and StartRecord;
end;

// 앞선 설치가 도중에 끊겼으면 정리한다. 바꾸던 중이었으면 옛 버전으로 되돌린다.
function CleanInterrupted: Boolean;
begin
  Result := True;
  if not HasMark(AppDir) then
    Exit;
  Log('끊긴 설치를 정리함');
  Unrecorded := not Exists(Staging('{#RecordFile}'));
  StartRecord;
  // 목록은 맨 나중에 옮기므로, .setup\new에 목록이 없고 .setup\old만 있으면 새 버전이 다 들어간 뒤에 끊긴 것이다.
  if DirExists(Staging('old')) and not FileExists(Staging('new\{#ListFile}')) then
    Result := RemoveOldVersion
  else
    Result := RollBack;
end;

// uninstall의 제거 기록이 이 앱의 것인가. Inno Setup의 제거 기록은 앞 64자가 종류, 그다음 128자가 AppId다.
function IsOurLog(const FileName: String): Boolean;
var
  Text: AnsiString;
begin
  Result := not IsLink(FileName) and LoadStringFromLockedFile(FileName, Text) and (Pos('Inno Setup Uninstall Log', Text) = 1) and
    (Copy(Text, 65, Length('{#AppName}') + 1) = '{#AppName}'#0);
end;

// 없거나 비어 있는 파일인가. Inno Setup은 제거 기록을 빈 파일로 먼저 만들고 설치가 끝날 때 적는다.
function NotWritten(const FileName: String): Boolean;
var
  Size: Int64;
begin
  Result := not Exists(FileName) or (not IsLink(FileName) and FileSize64(FileName, Size) and (Size = 0));
end;

// uninstall에 있는 이 앱의 제거 프로그램 파일. 기록(dat)이 이 앱의 것이면 번호가 같은 exe와 msg도 이 앱의 것이다.
// Broken이면(설치가 끊겼다) 기록이 아직 없거나 비어 있는 것도 고른다.
procedure PickUninstaller(const Broken: Boolean; const Paths, Marks: TStringList);
var
  Find: TFindRec;
  Folder, Path, Mark: String;
  Ours: Boolean;
begin
  Folder := AppDir + '\uninstall\';
  if IsLink(AppDir + '\uninstall') or not FindFirst(Folder + '*', Find) then
    Exit;
  try
    repeat
      if ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) or not FitsAny(Find.Name, Uninstaller) then
        Continue;
      Path := Folder + Find.Name;
      Mark := MarkOf(Path);
      Ours := IsOurLog(ChangeFileExt(Path, '.dat')) or (Broken and NotWritten(ChangeFileExt(Path, '.dat')));
      if CompareText(ExtractFileExt(Path), '.exe') = 0 then
        Ours := Ours and (Trim(VersionText(Path, 'FileDescription')) = 'Setup/Uninstall')
      else if CompareText(ExtractFileExt(Path), '.msg') = 0 then
        Ours := Ours and Starts(Bytes(Path, 0, 64), 'Inno Setup Messages (');
      if Ours and (Mark <> '') then begin
        Paths.Add('uninstall\' + Find.Name);
        Marks.Add(Mark);
      end;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// 끊긴 설치가 uninstall에 남긴 것을 지운다. 새로 설치하는 중이면 못 쓰게 된 제거 프로그램도 지워야 Inno가 같은 이름으로 다시 만든다.
procedure CleanUninstaller;
var
  Find: TFindRec;
  Paths, Marks: TStringList;
  Mark: String;
begin
  Paths := TStringList.Create;
  Marks := TStringList.Create;
  try
    if not Updating then
      PickUninstaller(Interrupted, Paths, Marks);
    // Inno Setup이 제거 프로그램을 쓰다가 꺼진 것. 설치가 끊긴 것이 확인되었고, 이름이 맞고, 실행 파일의 앞부분이다
    if Interrupted and not IsLink(AppDir + '\uninstall') and FindFirst(AppDir + '\uninstall\*', Find) then
      try
        repeat
          Mark := MarkOf(AppDir + '\uninstall\' + Find.Name);
          if Fits(Find.Name, 'is-<u10>.tmp') and (Mark <> '') and
             ((Find.SizeLow = 0) or (Bytes(AppDir + '\uninstall\' + Find.Name, 0, 2) = 'MZ')) then begin
            Paths.Add('uninstall\' + Find.Name);
            Marks.Add(Mark);
          end;
        until not FindNext(Find);
      finally
        FindClose(Find);
      end;
    DeleteFiles(AppDir, Paths, Marks);     // 표: 끊긴 설치가 남긴 제거 프로그램
  finally
    Paths.Free;
    Marks.Free;
  end;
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
    // 창도 없이 남은 앱의 도우미도 끝낸다. 창이 있는 앱은 끝내지 않는다. 앱이 띄우다가 죽어 멈춘 채로 남은 것은 도우미와 엔진이 함께일 수 있다.
    if (Apps.Count > 0) and (Apps[0] <> '0') and not AskToClose(Apps) then begin
      EndProcesses(Apps);
      EndProcesses(Parts);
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
// 파일만 바뀌기 때문이다. 실행 파일을 잡지 못하면 False다: 부른 쪽은 아무것도 바꾸지 않아야 한다.
// Kept는 [취소]를 누르면 어떻게 되는지 알리는 글이다.
function CloseAndHold(const Reason, Kept: String; const Silent: Boolean): Boolean;
var
  Apps, Parts: TStringList;
  Held: Boolean;
begin
  Apps := TStringList.Create;
  Parts := TStringList.Create;
  try
    while True do begin
      Result := EnsureClosed(Reason, Silent);
      if not Result then
        Exit;
      // 제거를 시작하기 전에는 무엇을 기다리는지 보일 화면이 없다. 말없이 오래 기다리지 않고 곧 아래에서 묻는다.
      if IsUninstaller and not Silent then
        Allow(3)
      else
        Allow(RetrySeconds);
      Held := Hold(AppDir + '\{#AppExe}');
      if Held and not AppIsRunning then
        Exit;
      // 잡기 전에 켠 앱이면 다시 닫는다. 그 이름으로 도는 사용자의 프로그램이면 그대로 두고 잡는다(IsOurProgram).
      LetGo;
      FindRunning(Apps, Parts);
      if (Apps.Count > 0) or (Parts.Count > 0) then
        Continue;
      if Held and Hold(AppDir + '\{#AppExe}') then
        Exit;
      Result := not Silent and AskRetry('{#AppName}의 실행 파일을 다른 프로그램이 쓰고 있습니다',
        '백신이나 백업 프로그램이 검사하는 중일 수 있습니다. 잠시 기다린 뒤 [다시 시도]를 누르세요. ' + Kept + #13#10#13#10 + AppDir + '\{#AppExe}');
      if not Result then
        Exit;
    end;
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

// Microsoft가 서명한 14.44 이상의 Visual C++ 재배포 패키지인가. 이름은 "Microsoft Visual C++ v14 Redistributable (x64) - 14.50.35719" 모양이다.
function RuntimeFileTrusted(const FileName: String): Boolean;
var
  Major, Minor: Cardinal;
  Product: String;
begin
  Product := VersionText(FileName, 'ProductName');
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

// 이 폴더의 앱을 가리키는 바로 가기인가. 바로 가기에는 대상이 있는 폴더가 UTF-16으로 적혀 있다.
function PointsHere(const Link, Folder: String): Boolean;
var
  Text: AnsiString;
  At, I: Integer;
begin
  Result := False;
  Text := Bytes(Link, 0, 65536);
  if Folder <> '' then
    for At := 1 to Length(Text) - Length(Folder) * 2 + 1 do begin
      I := 0;
      while (I < Length(Folder)) and (Ord(Text[At + I * 2]) + Ord(Text[At + I * 2 + 1]) * 256 = Ord(Folder[I + 1])) do
        I := I + 1;
      Result := I = Length(Folder);
      if Result then
        Exit;
    end;
end;

function WantsDesktopIcon: Boolean;
begin
  // 덮어 설치할 때는 있던 바로 가기만 새로 고친다.
  if Updating then
    Result := HadDesktop
  else        // 같은 이름으로 직접 만든 바로 가기가 있으면 바꾸지 않는다
    Result := DesktopCheck.Checked and not FileExists(ExpandConstant('{userdesktop}\{#AppName}.lnk'));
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
// 목록이 없어진 폴더를 덮어 설치해 고칠 때 이것으로 알아본다.
function IsOurs(const Folder: String): Boolean;
var
  Version: String;
begin
  Result := HasList(Folder, Version) or HasMark(Folder) or IsOurLog(Folder + '\uninstall\unins000.dat');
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
  HadDesktop := PointsHere(ExpandConstant('{userdesktop}\{#AppName}.lnk'), CleanFolder(WizardForm.PrevAppDir));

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
          '낮은 버전은 새 버전에서 바꾼 설정과 읽은 내용을 열지 못할 수 있습니다.';
        Warning.AdjustHeight;
        UpdateText.Top := Warning.Height + ScaleY(14);
      end;
    end;
    UpdateText.Caption := WizardForm.DirEdit.Text + #13#10#13#10 +
      '설정과 읽은 내용, 따로 받은 부품(영상·녹음 읽기, 말한 내용 찾기)은 그대로 둡니다.';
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

// Folder 안에서 설치할 수 있는 새 폴더. 첫 이름도 차 있으면 뒤에 번호를 붙인다. 100자를 넘거나 쓸 수 없으면 ''이다.
function FreeFolder(const Folder: String): String;
var
  I: Integer;
begin
  for I := 1 to 99 do begin
    Result := Folder + '\{#AppName}';
    if I > 1 then
      Result := Result + ' ' + IntToStr(I);
    if Length(Result) > MaxAppDir then
      Break;
    if not FileExists(Result) and IsEmpty(Result) then begin
      if not CanWrite(Result) then
        Break;
      Exit;
    end;
  end;
  Result := '';
end;

// 여기서는 아무것도 지우거나 바꾸지 않는다. 비어 있거나 우리가 설치한 폴더에만 설치한다.
function FolderAllowed: Boolean;
var
  Other: String;
begin
  Result := False;
  if Length(AppDir) > MaxAppDir then begin
    Tell('폴더 경로가 너무 깁니다', Format('%d자 이하인 폴더를 고르세요.', [MaxAppDir]));
    Exit;
  end;
  if not IsEmpty(AppDir) and not IsOurs(AppDir) then begin
    Other := FreeFolder(AppDir);
    if Other = '' then begin
      Tell('다른 파일이 있는 폴더입니다', Format('파일이 섞이지 않게 이 폴더에는 설치하지 않습니다. 그 안에 새 폴더를 만들 수도 없습니다(경로가 %d자를 넘거나 쓸 수 없는 폴더입니다). ' +
        '다른 폴더를 고르세요. 처음에 적혀 있던 폴더를 쓰면 됩니다.', [MaxAppDir]) + #13#10#13#10 + AppDir);
      Exit;
    end;
    WizardForm.DirEdit.Text := Other;
    Tell('다른 파일이 있는 폴더입니다', '파일이 섞이지 않게 그 안의 새 폴더로 바꿔 적었습니다. 맞으면 [설치]를 다시 누르고, 아니면 다른 폴더를 고르세요. ' +
      '압축을 풀어 쓰던 {#AppName} 폴더에는 덮어 설치하지 않습니다. 설정과 읽은 내용은 다른 곳에 있어 그대로 이어집니다.'#13#10#13#10 +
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
  CloseReason = '설치하려면 {#AppName}을 닫아야 합니다. 설정과 읽은 내용은 그대로 남습니다.';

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
  Allow(RetrySeconds);
  if not FolderAllowed then
    Exit;
  WaitPage.SetText('{#AppName}이 닫히기를 기다리고 있습니다.', '');
  // 끊긴 설치를 되돌리면 파일이 바뀌므로 그때는 앱부터 닫는다.
  Interrupted := Interrupted or HasMark(AppDir);
  if HasMark(AppDir) and not CloseAndHold(CloseReason, '[취소]를 누르면 아무것도 바꾸지 않습니다.', WizardSilent) then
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
// 끝난 뒤에도 Windows가 더 붙들고 있을 수 있어(ARM64의 x64 변환 캐시, 백신) 아무도 쓰지 않을 때까지 먼저 기다린다. 그 뒤는 Inno에 맡긴다.
// 여기서 기다린 시간은 파일을 바꾸며 기다리는 시간과 합쳐 {#WaitSeconds}초까지다.
procedure WaitForUninstaller;
var
  Handle: THandle;
  Error: Integer;
begin
  repeat
    Handle := CreateFile(ExpandConstant('{uninstallexe}'), $40010000, 0, 0, 3, 0, 0);     // 쓰기와 지우기, 공유 없음, OPEN_EXISTING
    Error := DLLGetLastError;
    if Handle <> THandle(-1) then
      CloseHandle(Handle);
  until (Handle <> THandle(-1)) or (Error <> ERROR_SHARING_VIOLATION) or not Wait(ExpandConstant('{uninstallexe}'));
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
  if not CloseAndHold('설치를 마치려면 {#AppName}을 닫아야 합니다. 설정과 읽은 내용은 그대로 남습니다.',
      '[취소]를 누르면 설치를 그만두고 전에 쓰던 것을 그대로 둡니다.', WizardSilent) then
    Abort;
#ifdef Testing
  Allow({#UninstallerSeconds});
  WaitForUninstaller;
  Allow(RetrySeconds);
#else
  Allow(RetrySeconds);
  WaitForUninstaller;
#endif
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
        if not Hold(Staging('new\{#AppExe}')) then
          SwapFailed('새 실행 파일을 다른 프로그램이 쓰고 있습니다. 백신이 검사하는 중일 수 있으니 잠시 뒤 다시 실행하세요.'#13#10#13#10 + Staging('new\{#AppExe}'));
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
  Paths, Marks: TStringList;
  I: Integer;
begin
  if CurStep = ssInstall then begin
    AppDirExisted := DirExists(AppDir);
    Started := True;
    Allow(RetrySeconds);
    // 파일을 풀기 전에 표식부터 만든다. 끊긴 뒤에 이 표식을 보고 정리한다.
    if not PutMark then begin
      Tell('설치를 시작하지 못했습니다', '아래 폴더에 쓸 수 없거나, 이 프로그램이 만들지 않은 파일이 들어 있습니다. 폴더를 열어 확인하고 다른 곳으로 옮긴 뒤 다시 실행하세요.'#13#10#13#10 +
        AppDir + '\.setup');
      Abort;
    end;
    CleanUninstaller;
    // Inno는 이 파일들을 고쳐 쓴다. 읽기 전용이 되어 있으면 업데이트도 제거도 실패한다.
    Paths := TStringList.Create;
    Marks := TStringList.Create;
    PickUninstaller(False, Paths, Marks);
    for I := 0 to Paths.Count - 1 do
      MakeWritable(AppDir + '\' + Paths[I]);
    Paths.Free;
    Marks.Free;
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
  // 취소했거나 실패했다. Inno가 되돌린 뒤에 불린다. 파일을 바꾼 뒤인데 실행 파일을 잡고 있지 않으면 그 사이 앱을 켰을 수 있다.
  if Swapped or (DirExists(Staging('old')) and (Holding = 0)) then
    Closed := CloseAndHold('설치를 마치지 못해 전에 쓰던 버전으로 되돌립니다. 그러려면 {#AppName}을 닫아야 합니다.',
      '[취소]를 누르면 지금은 되돌리지 않고, 설치 파일을 다시 실행할 때 되돌립니다.', WizardSilent)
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
  UninstallerMark := MarkOf(ExpandConstant('{uninstallexe}'));
  Allow(RetrySeconds);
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

// 앱이 부품을 받다가 남긴 임시 폴더에서 앱이 만든 파일. 앱의 기록(stash.py의 record)에 적힌 그 파일만이다.
// 기록을 남기지 않던 예전 버전의 폴더면 내용으로 확인한다(parts.py의 _proven과 같다): 받을 파일의 앞부분이나 부품 목록의 내용과 같은 것.
// 하나도 확인되지 않으면 False다. 모르는 파일은 어느 쪽이든 고르지 않는다.
const
  Archives = 'download|ffmpeg.zip|engine.tar.gz|model.gguf';

procedure PickListed(const Root, Folder: String; const Sums, Names, Marks: TStringList);
var
  Find: TFindRec;
  Path, Mark: String;
  Unread: Boolean;
  I: Integer;
begin
  if IsLink(Root + '\' + Folder) or not FindFirst(Root + '\' + Folder + '\*', Find) then
    Exit;
  try
    repeat
      if (Find.Name = '.') or (Find.Name = '..') then
        Continue;
      Path := Folder + '\' + Find.Name;
      if (Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then begin
        PickListed(Root, Path, Sums, Names, Marks);
        Continue;
      end;
      Mark := MarkOf(Root + '\' + Path);
      for I := 0 to Sums.Count - 1 do
        if (Mark <> '') and (Pos(IntToStr(Int64(Find.SizeHigh) * 4294967296 + Find.SizeLow) + '|', Sums[I]) = 1) and
           IsIntact(Root + '\' + Path, Sums[I], Unread) then begin
          Names.Add(Path);
          Marks.Add(Mark);
          Break;
        end;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
end;

// 앱이 쓰는 자리인가(stash.py의 _allowed와 같다). 기록은 앱이 만든 것인지 확인하는 데만 쓴다: 번호가 맞아도 다른 자리의 것은 지우지 않는다.
// Paths는 부품의 자리 모두이다. 폴더 밖은 그 자리 옆에 앱이 만드는 임시 이름뿐이다.
function IsStashPlace(const Folder, Name: String; const Paths: TStringList): Boolean;
var
  Place, Top: String;
begin
  if Copy(Name, 1, 3) = '..\' then begin
    Place := Copy(Name, 4, Length(Name) - 25);
    Result := (Paths.IndexOf(Place) >= 0) and Fits(Copy(Name, Length(Place) + 4, 100), '.<h8>.noseout-part');
    Exit;
  end;
  Top := Copy(Name, 1, Where('\', Name + '\') - 1);
  if Top = Name then
    Result := FitsAny(Name, 'record|in-use|' + Archives)
  else
    Result := FitsAny(Top, 'files|files-<d1>|expanded') and (Where('.\', Name + '\') = 0) and (Where(' \', Name + '\') = 0);
  Result := Result and not BehindLink(Folder, Name);
end;

function PickStash(const Name: String; const Names, Marks: TStringList): Boolean;
var
  Folder, Pending, Mark: String;
  Paths, Sums, Heads, Folders: TStringList;
  Files: TArrayOfString;
  I, K: Integer;
  Size: Int64;
begin
  Folder := AppDir + '\' + Name;
  Result := False;
  Names.Clear;
  Marks.Clear;
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  Heads := TStringList.Create;
  Folders := TStringList.Create;
  try
    ReadParts(Paths, Sums);
    if Exists(Folder + '\record') then begin
      Result := ReadRecord(Folder, 'record', 'NoseOut parts', Names, Marks, Pending);
      for I := Names.Count - 1 downto 0 do
        if not IsStashPlace(Folder, Names[I], Paths) then begin
          Names.Delete(I);
          Marks.Delete(I);
        end;
      Exit;
    end;
    ReadHeads(Heads, Folders);
    Files := StringSplit(Archives, ['|'], stAll);
    for I := 0 to GetArrayLength(Files) - 1 do begin
      Mark := MarkOf(Folder + '\' + Files[I]);
      if (Mark = '') or not FileSize64(Folder + '\' + Files[I], Size) or (Size = 0) then
        Continue;
      for K := 0 to Heads.Count - 1 do
        if StartsBytes(Bytes(Folder + '\' + Files[I], 0, Length(Heads[K]) div 2), Heads[K]) then begin
          Names.Add(Files[I]);
          Marks.Add(Mark);
          Break;
        end;
      // 앱이 받던 자리에 다른 파일이 있으면 앱도 이 폴더를 쓰지 않는다
      if (Files[I] = 'download') and (Names.Count = 0) then
        Exit;
    end;
    PickListed(Folder, 'files', Sums, Names, Marks);
    PickListed(Folder, 'expanded', Sums, Names, Marks);
    Result := (Names.Count > 0) or (Folders.IndexOf(Name) >= 0);
    // 빈 파일은 앱의 폴더라는 것이 확인되었을 때만
    if Result then
      for I := 0 to 1 do begin
        Files := ['in-use', 'download'];
        Mark := MarkOf(Folder + '\' + Files[I]);
        if (Mark <> '') and FileSize64(Folder + '\' + Files[I], Size) and (Size = 0) then begin
          Names.Add(Files[I]);
          Marks.Add(Mark);
        end;
      end;
    Result := Names.Count > 0;
  finally
    Paths.Free;
    Sums.Free;
    Heads.Free;
    Folders.Free;
  end;
end;

const
  StashFolders = '.ffmpeg-download-<h32>|.transcribe-download-<h32>';

// 받은 부품과, 받다가 끊긴 임시 폴더를 지운다. 모르는 파일이나 연결이 있으면 그것과 폴더는 남는다.
function RemoveDownloads: Boolean;
var
  Folders, Paths, Sums, Names, Marks: TStringList;
  Own: String;
  I, K: Integer;
begin
  Folders := TStringList.Create;
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  Names := TStringList.Create;
  Marks := TStringList.Create;
  try
    ReadParts(Paths, Sums);
    Result := PickIntact(AppDir, Paths, Sums, Names, Marks);
    Result := DeleteFiles(AppDir, Names, Marks) and Result;     // 표: 받은 부품
    for I := 0 to Paths.Count - 1 do
      RemoveEmptyParents(AppDir, Paths[I]);
    ListFolders(AppDir, StashFolders, Folders);
    for I := 0 to Folders.Count - 1 do
      if PickStash(Folders[I], Names, Marks) then begin
        // 기록은 적힌 것을 다 지운 뒤에 지운다. 남은 것이 있으면 기록이 있어야 다음에도 앱의 것인 줄 안다.
        Own := '';
        K := Names.IndexOf('record');
        if K >= 0 then begin
          Own := Marks[K];
          for K := Names.Count - 1 downto 0 do
            if Names[K] = 'record' then begin
              Names.Delete(K);
              Marks.Delete(K);
            end;
        end;
        if not DeleteFiles(AppDir + '\' + Folders[I], Names, Marks) then     // 표: 받다가 끊긴 폴더
          Result := False
        else if Own <> '' then
          Result := DeleteOne(AppDir + '\' + Folders[I], 'record', Own) and Result;     // 표: 받다가 끊긴 폴더
        RemoveEmpty(AppDir + '\' + Folders[I]);
      end;
  finally
    Folders.Free;
    Paths.Free;
    Sums.Free;
    Names.Free;
    Marks.Free;
  end;
end;

// Names 가운데 설치 폴더에 받은 그대로 있는 프로그램이 하나라도 있는가. 작은 것부터 읽는다.
function HasPart(const Start: String): Boolean;
var
  Paths, Sums, Sizes: TStringList;
  Unread: Boolean;
  I, K: Integer;
begin
  Result := False;
  Paths := TStringList.Create;
  Sums := TStringList.Create;
  Sizes := TStringList.Create;
  try
    ReadParts(Paths, Sums);
    for I := 0 to Paths.Count - 1 do
      if (Pos(Start, Paths[I]) = 1) and (Pos(ExtractFileExt(Paths[I]), '.exe.dll.gguf') > 0) and FileExists(AppDir + '\' + Paths[I]) and
         not BehindLink(AppDir, Paths[I]) then
        Sizes.Add(Format('%.12d', [StrToInt64(Copy(Sums[I], 1, Pos('|', Sums[I]) - 1))]) + '|' + IntToStr(I));
    Sizes.Sorted := True;
    for I := 0 to Sizes.Count - 1 do begin
      K := StrToInt(Copy(Sizes[I], 14, 10));
      Result := Result or IsIntact(AppDir + '\' + Paths[K], Sums[K], Unread);
      if Result then
        Break;
    end;
  finally
    Paths.Free;
    Sums.Free;
    Sizes.Free;
  end;
end;

// 함께 지워지는 부품을 알리는 글. 실제로 지울 것이 있을 때만 적는다.
function PartsText: String;
var
  Folders, Names, Marks: TStringList;
  Kinds: String;
  Unfinished: Boolean;
  I: Integer;
begin
  Result := '';
  if HasPart('vendor\ffmpeg\') then
    Kinds := '영상·녹음 읽기';
  if HasPart('vendor\transcribe\') or HasPart('models\') then begin
    if Kinds <> '' then
      Kinds := Kinds + ', ';
    Kinds := Kinds + '말한 내용 찾기';
  end;
  Unfinished := False;
  Folders := TStringList.Create;
  Names := TStringList.Create;
  Marks := TStringList.Create;
  try
    ListFolders(AppDir, StashFolders, Folders);
    for I := 0 to Folders.Count - 1 do
      Unfinished := Unfinished or PickStash(Folders[I], Names, Marks);
  finally
    Folders.Free;
    Names.Free;
    Marks.Free;
  end;
  if Kinds <> '' then
    Result := '따로 받은 부품(' + Kinds + ')은 함께 지워집니다. 다시 설치해서 쓰려면 또 받아야 합니다.'
  else if Unfinished then
    Result := '받다가 멈춘 부품은 함께 지워집니다.';
end;

// 설정 폴더에 앱이 만드는 이름. 이름이 맞아도 IsMade가 내용까지 확인한 것만 지운다. 이 틀이 src와 맞는지는 tests/test_installer.py가 확인한다.
// 색인과 딸린 파일은 함께 있어야 쓸 수 있는 묶음이라 모두 지우거나 모두 남긴다. 설정과 지우기 표시를 먼저 두어, 그 뒤의 것을 볼 때 이 폴더가
// 앱의 것인지 이미 알게 한다.
const
  DataFiles = 'settings.json|settings.json.<r8>.tmp|settings.json.bad|settings.json.bad-<d1>|' +
    'erase-all.json|erase-all.json.<r8>.tmp|' +
    'index.sqlite|index.sqlite-wal|index.sqlite-shm|index.sqlite-journal|index.sqlite.reading|index.sqlite.reading.new|' +
    'code.sqlite|code.sqlite-wal|code.sqlite-shm|code.sqlite-journal|code.sqlite.reading|code.sqlite.reading.new|' +
    'names.sqlite|names.sqlite-wal|names.sqlite-shm|names.sqlite-journal|' +
    'device.json|device.json.<r8>.tmp|etilqs_<a15>|' +
    'app.log|app.log.1|app.log.2|app.lock|startup-error.log|migrated-from-DigUpWin.json';
  WorkingFolders = 'noseout-audio-<r8>|noseout-video-<r8>|noseout-pdf-<r8>|noseout-check-<r8>';
  HalfMoved = '.migrating-<d1>-<h8>';      // 예전 이름의 폴더에서 옮겨 오다 꺼져 설정 폴더 옆에 남은 복사본(paths.py)

// 앱의 색인인가: SQLite 파일이고 앱의 표가 있다. 방금 만든 색인은 표가 아직 -wal에만 있을 수 있다.
function IsIndex(const Path: String): Boolean;
var
  Text: AnsiString;
  One, Two: String;
begin
  One := 'CREATE TABLE files';
  Two := 'CREATE TABLE segments';
  if CompareText(ExtractFileName(Path), 'names.sqlite') = 0 then begin
    One := 'CREATE TABLE entries';
    Two := 'CREATE TABLE roots';
  end;
  Text := Tables(Path);
  Result := Text <> '';
  if Result and ((Pos(One, Text) = 0) or (Pos(Two, Text) = 0)) then begin
    Text := Bytes(Path + '-wal', 0, 1048576);
    Result := StartsBytes(Text, '377F06') and (Pos(One, Text) > 0) and (Pos(Two, Text) > 0);
  end;
end;

// 파일을 끝까지 읽는다. 전원이 나가 못 쓴 자리는 0으로 읽히므로 끝의 0은 뺀다. 읽지 못했거나 0 뒤에 다른 것이 있으면 False다.
function ReadWhole(const FileName: String; var Text: AnsiString): Boolean;
var
  Size: Int64;
  P: Integer;
begin
  Text := '';
  Result := FileSize64(FileName, Size) and (Size < 2147483647);
  if not Result or (Size = 0) then
    Exit;
  Text := Bytes(FileName, 0, Size);
  P := Pos(#0, Text + #0);
  Result := (Length(Text) = Size) and (Copy(Text, P, Size) = StringOfChar(#0, Size - P + 1));
  Text := Copy(Text, 1, P - 1);
end;

function LinesOf(const Text: AnsiString): TArrayOfString;
var
  I: Integer;
begin
  Result := StringSplit(Utf8Decode(Text), [#10], stAll);
  for I := 0 to GetArrayLength(Result) - 1 do
    if Copy(Result[I], Length(Result[I]), 1) = #13 then
      Result[I] := Copy(Result[I], 1, Length(Result[I]) - 1);
end;

// 기록(app.log)에 첫 줄의 표지가 없던 때 앱이 적던 글 모두. *는 그때그때 다른 것이다. 이제는 늘지 않는다.
const
  OldLog = '* file(s) in the place of a part are not what the app received and were left alone|' +
    '* is deprecated; using it because * is not set. Rename it to *.|* is in use by a running NoseOut; not migrating this time|' +
    'a chosen folder cannot be reached; only files in excluded folders are erased for now|a download stopped: *|' +
    'a download was sent to an address that is not https|a download will be tried again (*)|' +
    'a downloaded part (*) did not match the list and was deleted|a folder could not be counted|a license text was not put in place|' +
    'a received program could not be opened for checking|a recording could not be opened for transcription|' +
    'a temporary folder for parts could not be opened for clearing|a temporary folder for parts could not be removed now|' +
    'an example could not be checked|analysing chosen files failed|app folder not writable (*), using *|automatic indexing failed|' +
    'cannot find ignore rules of *|cannot read ignore rules in *|capture search failed|capture: could not read a candidate|' +
    'capture: image engine failed|code search failed|color scheme is not supported by this Qt|could not create a job for media tools|' +
    'could not let a media tool run|could not note the file being read|could not put a part in place: * (*)|could not remove the reading note|' +
    'could not tie a media tool to the app|counting a folder failed|damaged settings could not be copied: *|damaged settings kept as *|' +
    'engine lost while reading a * file; launching it again|filling file dates failed|git * could not read ignore rules in *|git * exited * in *|' +
    'git * refused *|git check-ignore failed in *|git failed in *|index * not usable for search: *|index stats failed|indexing failed|' +
    'Korean Qt translation not found|media player has no backend|media player is not available|media player: * *|MFT registration failed: *|' +
    'name list update failed|name search failed|narrowed name search failed|narrowed search failed|no picture from the video decoder (*)|' +
    'open failed|parts were not received (*: *)|photo date not checked: *|places of a part are taken: *|preview failed|' +
    'reading dates in the query failed|receiving parts did not stop in time|receiving parts failed|refreshing file dates failed|' +
    'removed * working folders left by an earlier run|reveal failed|rewrote * in * s (* MB)|' +
    'runtime alias differs from installed *, kept as is: *|runtime alias prepared in app folder: *|search engine closed: not used for a while|' +
    'search engine connection lost; launching it again|search engine launch * of * failed|search engine start failed|search failed|' +
    'search index refresh failed|search index reload failed|search without the engine failed|' +
    'settings and indexes copied from * to * and verified; the old folder was kept|settings applied: *|settings apply failed|' +
    'settings became readable|settings could not be read again: *|settings migration from * failed, keeping the old folder: *|' +
    'settings rollback step failed|settings save failed|settings unreadable: *|something in a temporary folder for parts was left as it is|' +
    'startup entry moved to the current exe|startup entry update failed|the app ended while reading a file (*)|' +
    'the archive of * does not hold the listed files|the download server answered *|the engine failed on a * input|' +
    'the pace could not be measured|the received * is not the expected file and was not started|the search engine did not start again|' +
    'the search engine was found dead|the speech engine stopped: *|the text engine stopped while adding a transcript; launching it again|' +
    'transcription failed|transcription parts were refused: *|transcription stopped: *|unexpected error in a hangul document|' +
    'unexpected error while indexing a * file|unhandled error|unreadable settings could not be copied: *|unreadable settings kept as *|' +
    'update check failed|update check: status *, *|update settings save failed|USN poll failed|USN poll failed for *: *|' +
    'watch could not read the index|watch problem *: *|watcher failed: *|window position save failed|Windows OCR could not be prepared|' +
    'Windows OCR failed on a picture';
  Traced = 'Traceback (most recent call last):';

// 첫 줄의 표지가 없던 때의 기록인가: 처음부터 끝까지 앱이 적던 글과, 앱의 코드를 지나간 오류뿐이다.
function IsOldLog(const Text: AnsiString): Boolean;
var
  Lines, Known: TArrayOfString;
  Line: String;
  InTrace, Ours: Boolean;
  I, K, Count: Integer;
begin
  Result := True;
  InTrace := False;
  Ours := True;
  K := 0;
  Known := StringSplit(OldLog, ['|'], stAll);
  Lines := LinesOf(Text);
  for I := 0 to GetArrayLength(Lines) - 1 do begin
    Line := Lines[I];
    if (I > 0) and (I = GetArrayLength(Lines) - 1) and (Line = '') then
      Break;
    if WildcardMatch(Line, '????-??-?? ??:??:??,??? *') then begin
      Result := Ours and FitsAny(Copy(Line, 1, 24), '<d4>-<d2>-<d2> <d2>:<d2>:<d2>,<d3> ');
      Line := Copy(Line, 25, Length(Line));
      Result := Result and (Where('|' + Copy(Line, 1, Where(' ', Line) - 1) + '|', '|INFO|WARNING|ERROR|') > 0);
      Line := Copy(Line, Where(' ', Line) + 1, Length(Line));
      Count := 0;                       // 같은 글이 이어질 때가 많아 앞에서 맞은 것부터 견준다
      while (Count < GetArrayLength(Known)) and not WildcardMatch(Line, Known[K]) do begin
        K := (K + 1) mod GetArrayLength(Known);
        Count := Count + 1;
      end;
      Result := Result and (Count < GetArrayLength(Known));
      InTrace := False;
      Ours := True;
    end else if (Line = Traced) and (I > 0) then begin
      Ours := Ours and InTrace;
      InTrace := True;
    end else begin
      Result := InTrace;
      Ours := Ours or (Where('noseout\', Line) > 0);
    end;
    if not Result then
      Exit;
  end;
  Result := Ours;
end;

// 첫 줄의 표지가 없던 때의, 앱을 켜지 못한 까닭인가: 한 줄이거나, run_app.py에서 시작한 오류다.
function IsOldStartupError(const Text: AnsiString): Boolean;
var
  Lines: TArrayOfString;
  I, Count: Integer;
begin
  Result := False;
  Lines := LinesOf(Text);
  Count := GetArrayLength(Lines);
  if (Count > 1) and (Lines[Count - 1] = '') then
    Count := Count - 1;
  if Count = 1 then
    Result := WildcardMatch(Lines[0], 'Microsoft Visual C++ runtime missing or older than 14.44: ?*') or WildcardMatch(Lines[0], 'runtime setup failed: ?*')
  else if (Count > 1) and (Lines[0] = Traced) and (Where('  File "', Lines[1]) = 1) then
    for I := 1 to Count - 1 do
      Result := Result or WildcardMatch(Lines[I], '  File "*run_app.py", line *');
end;

// 앱의 설정에 있는 항목과 그 값의 모양: S 글, B 참과 거짓, N 수, [S와 [N은 그것의 목록. v0.1.0부터 쓴 것이 모두 있다.
const
  SettingKeys = '|folders=[S|hotkey=S|exclusions=[S|watch=B|code_folders=[S|code_editor=S|name_folders=[S|extra_files=[S|' +
    'launch_at_login=B|start_in_tray=B|theme=S|large_view=S|result_view=S|window_small=[N|window_large=[N|name_method=S|transcribe=B|' +
    'update_check=S|update_tried=N|update_checked=N|update_latest=S|update_skipped=S|update_asks=N|first_day=S|searches=N|parts_later=[S|' +
    'device=S|';

// 값 하나가 그 모양인가. Cut이면 적다가 끝난 것인가이다.
function IsValue(const Kind, Value: String; const Cut: Boolean): Boolean;
var
  Text: String;
  I: Integer;
begin
  Text := Value;
  Result := Cut and (Text = '');
  if Kind = 'S' then begin
    StringChangeEx(Text, '\\', '__', True);
    StringChangeEx(Text, '\"', '__', True);
    I := Where('"', Copy(Text, 2, Length(Text)));
    Result := Result or (Copy(Text, 1, 1) = '"') and ((I > 0) and (I = Length(Text) - 1) or Cut and (I = 0));
  end else if Kind = 'B' then
    Result := Result or (Text = 'true') or (Text = 'false') or Cut and ((Where(Text, 'true') = 1) or (Where(Text, 'false') = 1))
  else if Kind = 'N' then begin
    Result := Result or (Text <> '');
    for I := 1 to Length(Text) do
      Result := Result and (Pos(Copy(Text, I, 1), '0123456789+-.e') > 0);
  end else
    Result := Result or (Text = '[]');
end;

// 앱이 저장한 설정인가(app.py의 Settings.save). 앱은 항목과 값을 한 줄에 하나씩 적는다. 모르는 항목이나 다른 모양이 한 줄이라도 있으면 아니다.
// Cut이면 쓰다가 꺼져 중간에서 끝난 것도 맞다. 그때도 첫 항목(folders)은 있어야 한다.
function IsSettings(const Text: AnsiString; const Cut: Boolean): Boolean;
var
  Lines: TArrayOfString;
  Line, Value, Key, Kind, Seen: String;
  State, Next, I, P: Integer;                 // 다음 줄에 올 것. 0 항목, 1 끝의 }, 2 목록의 값, 3 목록의 ], 4 없음
  Comma: Boolean;
begin
  Lines := LinesOf(Text);
  Result := Lines[0] = '{';
  Seen := '|';
  State := 0;
  for I := 1 to GetArrayLength(Lines) - 1 do begin
    if not Result then
      Exit;
    Line := Lines[I];
    Comma := Copy(Line, Length(Line), 1) = ',';
    Value := Copy(Line, 1, Length(Line) - Ord(Comma));
    Next := -1;
    P := 0;
    if State = 0 then begin
      P := Where('": ', Line);
      Key := Copy(Line, 4, P - 4);
      if (P > 4) and (Copy(Line, 1, 3) = '  "') and (Where('|' + Key + '=', SettingKeys) > 0) and (Where('|' + Key + '|', Seen) = 0) then begin
        Kind := Copy(SettingKeys, Where('|' + Key + '=', SettingKeys) + Length(Key) + 2, 2);
        Value := Copy(Value, P + 3, Length(Value));
        if (Copy(Kind, 1, 1) = '[') and (Value = '[') and not Comma then
          Next := 2
        else if IsValue(Copy(Kind, 1, 1), Value, False) then
          Next := 1 - Ord(Comma);
        if Next >= 0 then
          Seen := Seen + Key + '|';
      end else
        P := 0;
    end else if (State = 1) and (Line = '}') then
      Next := 4
    else if (State = 2) and (Copy(Line, 1, 4) = '    ') and IsValue(Copy(Kind, 2, 1), Copy(Value, 5, Length(Value)), False) then
      Next := 3 - Ord(Comma)
    else if (State = 3) and (Value = '  ]') then
      Next := 1 - Ord(Comma);
    if (Next < 0) and Cut and (I = GetArrayLength(Lines) - 1) then begin      // 적다가 끝난 줄
      Result := Trim(Line) = '';
      if State = 2 then
        Result := Result or (Copy(Line, 1, 4) = '    ') and IsValue(Copy(Kind, 2, 1), Copy(Line, 5, Length(Line)), True)
      else if P > 0 then
        Result := IsValue(Copy(Kind, 1, 1), Value, True)
      else if (State = 0) and (Copy(Line, 1, 3) = '  "') then begin
        Key := Copy(Line, 4, Length(Line));
        if (Copy(Key, Length(Key), 1) = '"') or (Copy(Key, Length(Key) - 1, 2) = '":') then
          Key := Copy(Key, 1, Where('"', Key) - 1) + '=';
        Result := Where('|' + Key, SettingKeys) > 0;
      end;
      Next := State;
    end;
    Result := Result and (Next >= 0);
    State := Next;
  end;
  Result := Result and (Where('|folders|', Seen) > 0) and
    (Cut or (State = 4) and (Where('|hotkey|', Seen) > 0) and (Where('|exclusions|', Seen) > 0));
end;

// Text의 P번째부터 What인가. 맞으면 P를 그 뒤로 옮긴다. 글이 What의 중간에서 끝났으면 쓰다 만 것이라 맞는 것으로 본다.
function Eat(const Text: AnsiString; var P: Integer; const What: String): Boolean;
var
  Count: Integer;
begin
  Count := Length(Text) - P + 1;
  if Count > Length(What) then
    Count := Length(What);
  Result := String(Copy(Text, P, Count)) = Copy(What, 1, Count);
  if Result then
    P := P + Count;
end;

// 글의 나머지와 닫는 따옴표. json.dumps는 영어 밖의 글자를 \u로 적는다.
function EatText(const Text: AnsiString; var P: Integer): Boolean;
begin
  Result := True;
  while Result and (P <= Length(Text)) and (Text[P] <> '"') do begin
    Result := (Ord(Text[P]) >= 32) and (Ord(Text[P]) < 127);
    if Text[P] = '\' then
      P := P + 1;
    P := P + 1;
  end;
  Result := Result and Eat(Text, P, '"');
end;

// 모두 지우는 중이라는 표시인가(erase.py의 begin, _remains): {"old": true}나 {"old": false, "only": ["…", "…"]}. 쓰다가 중간에서 끝난 것도 맞다.
function IsEraseMark(const Text: AnsiString): Boolean;
var
  P: Integer;
begin
  P := 1;
  Result := Starts(Text, '{"old": ') and Eat(Text, P, '{"old": ') and (Eat(Text, P, 'true') or Eat(Text, P, 'false'));
  if Result and Eat(Text, P, ', "only": [') and not Eat(Text, P, ']') then begin
    repeat
      Result := Eat(Text, P, '"') and EatText(Text, P);
    until not Result or (P > Length(Text)) or not Eat(Text, P, ', ');
    Result := Result and Eat(Text, P, ']');
  end;
  Result := Result and Eat(Text, P, '}') and (P > Length(Text));
end;

// 쪽지에 적힌 파일 하나: {"path": "…", "size": 1, "mtime": 2.0, "inode": 3}. 파일 번호는 없을 수 있다. 닫는 }는 부른 쪽이 본다.
function EatNoted(const Text: AnsiString; var P: Integer): Boolean;
var
  Keys: TArrayOfString;
  First, K: Integer;
begin
  Result := Eat(Text, P, '{"path": "') and EatText(Text, P);
  Keys := [', "size": ', ', "mtime": ', ', "inode": '];
  for K := 0 to 2 do begin
    First := P;
    if not Result or not Eat(Text, P, Keys[K]) then begin
      P := First;
      Result := Result and (K = 2);
      Exit;
    end;
    First := P;
    while (P <= Length(Text)) and (Pos(Copy(Text, P, 1), '0123456789+-.e') > 0) do
      P := P + 1;
    Result := (P > First) or (P > Length(Text));
  end;
end;

// 지금 읽는 파일을 적은 쪽지인가(reading.py). 미리 풀던 사진이 있으면 "ahead"에 같은 모양으로 들어 있다. 쓰다가 꺼져 중간에서 끝난 것도 맞다.
function IsNote(const Text: AnsiString): Boolean;
var
  P: Integer;
begin
  P := 1;
  Result := EatNoted(Text, P);
  if Result and Eat(Text, P, ', "ahead": [') then begin
    repeat
      Result := EatNoted(Text, P) and Eat(Text, P, '}');
    until not Result or (P > Length(Text)) or not Eat(Text, P, ', ');
    Result := Result and Eat(Text, P, ']');
  end;
  Result := Result and Eat(Text, P, '}') and (P > Length(Text));
end;

// 잰 그래픽카드를 적은 파일(devices.py의 Choice와 그 안의 Seen)의 항목과 값의 모양. 늘 이 차례다. H는 16진수로 적은 해시, 나머지는 SettingKeys와 같다.
const
  ChoiceKeys = 'mark=H|way=S|title=S|shared=B|nth=N|cpu_seconds=N';
  SeenKeys = 'title=S|shared=B|result=S|tries=N|seconds=N|text_seconds=N';

// 줄을 바꾼 뒤 What인가
function EatLine(const Text: AnsiString; var P: Integer; const What: String): Boolean;
begin
  if (P <= Length(Text)) and (Text[P] = #13) then
    P := P + 1;
  Result := Eat(Text, P, #10) and Eat(Text, P, What);
end;

// 값 하나. 여기의 글에는 영어 밖의 글자도 그대로 적힌다.
function EatValue(const Text: AnsiString; var P: Integer; const Kind: String): Boolean;
var
  First: Integer;
begin
  First := P;
  if Kind = 'B' then
    Result := Eat(Text, P, 'true') or Eat(Text, P, 'false')
  else if Kind = 'N' then begin
    while (P <= Length(Text)) and (Pos(Copy(Text, P, 1), '0123456789+-.e') > 0) do
      P := P + 1;
    Result := (P > First) or (P > Length(Text));
  end else begin
    Result := Eat(Text, P, '"');
    while Result and (P <= Length(Text)) and (Text[P] <> '"') do begin
      Result := (Ord(Text[P]) >= 32) and ((Kind = 'S') or (Pos(Copy(Text, P, 1), '0123456789abcdef') > 0));
      if Text[P] = '\' then
        P := P + 1;
      P := P + 1;
    end;
    Result := Result and Eat(Text, P, '"');
  end;
end;

// 한 줄에 하나씩 적힌 항목들
function EatKeys(const Text: AnsiString; var P: Integer; const Keys, Indent: String): Boolean;
var
  Items: TArrayOfString;
  I, K: Integer;
begin
  Result := True;
  Items := StringSplit(Keys, ['|'], stAll);
  for I := 0 to GetArrayLength(Items) - 1 do begin
    K := Pos('=', Items[I]);
    Result := Result and ((I = 0) or Eat(Text, P, ',')) and EatLine(Text, P, Indent + '"' + Copy(Items[I], 1, K - 1) + '": ') and
      EatValue(Text, P, Copy(Items[I], K + 1, 1));
  end;
end;

// 그 파일인가(devices.py의 Chooser._remember). 그래픽카드는 없거나 여럿일 수 있다. 쓰다가 꺼져 중간에서 끝난 것도 맞다. 첫 항목은 있어야 한다.
function IsChoice(const Text: AnsiString): Boolean;
var
  P: Integer;
begin
  P := 1;
  Result := (Starts(Text, '{'#13#10' "mark": ') or Starts(Text, '{'#10' "mark": ')) and Eat(Text, P, '{') and EatKeys(Text, P, ChoiceKeys, ' ') and
    Eat(Text, P, ',') and EatLine(Text, P, ' "cards": {');
  if Result and not Eat(Text, P, '}') then begin
    repeat
      Result := EatLine(Text, P, '  ') and EatValue(Text, P, 'S') and Eat(Text, P, ': {') and EatKeys(Text, P, SeenKeys, '   ') and EatLine(Text, P, '  }');
    until not Result or (P > Length(Text)) or not Eat(Text, P, ',');
    Result := Result and EatLine(Text, P, ' }');
  end;
  Result := Result and EatLine(Text, P, '}') and (P > Length(Text));
end;

// 이름이 DataFiles와 맞는 파일을 정말 앱이 만들었는가. Certain은 이 폴더에 앱의 색인, 설정, 지우기 표시가 있다는 것이 이미 확인되었는가이다.
// 비어 있는 파일은 그때만 앱의 것으로 본다. 설정, 표시, 기록, 쪽지, 잰 그래픽카드는 끝까지 읽어 처음부터 끝까지 앱이 적는 모양일 때만 앱의 것이다.
function IsMade(const Dir, Name: String; const Certain: Boolean): Boolean;
var
  Head, Text: AnsiString;
  Index: String;
  Blank: Boolean;
  Size: Int64;
  P: Integer;
begin
  Head := Bytes(Dir + '\' + Name, 0, 65536);
  Blank := (Head = '') or (Head[1] = #0);
  P := Pos('.sqlite', Name);
  if P > 0 then begin
    Index := Copy(Name, 1, P + 6);
    Result := IsIndex(Dir + '\' + Index);
    // 모두 지우다가 꺼졌으면 색인은 없거나 비어 있고 딸린 파일만 남는다
    if not Result and Certain then
      Result := not Exists(Dir + '\' + Index) or (FileSize64(Dir + '\' + Index, Size) and (Size = 0));
    if not Result or (Name = Index) then
      Exit;
    case Copy(Name, P + 7, 10) of
      '-wal': Result := (Head = '') or StartsBytes(Head, '377F06');
      '-shm': Result := Blank or StartsBytes(Head, '18E22D00');
      '-journal': Result := Blank or StartsBytes(Head, 'D9D505F9');
    else
      Result := ReadWhole(Dir + '\' + Name, Text) and IsNote(Text);
    end;
  end else if (Pos('settings.json', Name) = 1) or (Pos('erase-all.json', Name) = 1) or (Pos('device.json', Name) = 1) or
     (Pos('app.log', Name) = 1) or (Name = 'startup-error.log') then begin
    Result := ReadWhole(Dir + '\' + Name, Text);
    if Text = '' then
      Result := Result and Certain and (Name <> 'settings.json')
    else if Pos('settings.json', Name) = 1 then
      Result := Result and IsSettings(Text, Name <> 'settings.json')        // 깨져서 따로 둔 것과 쓰다 만 것은 중간에서 끝날 수 있다
    else if Pos('erase-all.json', Name) = 1 then
      Result := Result and IsEraseMark(Text) and ((Name <> 'erase-all.json') or (Text[Length(Text)] = '}'))
    else if Pos('device.json', Name) = 1 then
      Result := Result and IsChoice(Text) and ((Name <> 'device.json') or (Copy(Text, Length(Text) - 1, 2) = #10'}'))      // 들여 쓰지 않은 }는 맨 끝뿐이다
    else if Starts(Text, 'NoseOut log 2'#13) or Starts(Text, 'NoseOut log 2'#10) then
      Result := True                                                       // 지금의 기록(logs.py)은 첫 줄의 표지로 안다
    else if Name = 'startup-error.log' then
      Result := Result and IsOldStartupError(Text)
    else
      Result := Result and IsOldLog(Text);
  end else if Pos('etilqs_', Name) = 1 then
    // SQLite가 색인을 다시 쓸 때의 사본. 내용은 색인의 조각이라 모양이 없지만, SQLite는 만들 때 숨김과 임시 표시를 함께 붙인다
    Result := (GetFileAttributes(Dir + '\' + Name) and $102) = $102
  else if Name = 'app.lock' then begin       // QLockFile: 첫 줄은 프로세스 번호, 둘째 줄은 앱 이름
    P := Pos(#10, Head);
    Result := (Blank and Certain) or ((P > 1) and Fits(Trim(Copy(Head, 1, P - 1)), '<d1>') and (Length(Head) > P));
  end else
    Result := Starts(Head, '{') and (Pos('"verified": ', Head) > 0) and (Pos('"old_folder_kept": ', Head) > 0);
end;

// 소리·장면·PDF를 읽을 때 만드는 임시 폴더(workdir.py)에서 앱이 만든 파일을 고른다. 표식이 온전하면 이름과 머리가 맞는 것만 고르고 모르는 파일은 둔다.
// 표식이 없거나 비어 있으면(옛 버전, 만들자마자 꺼진 것) 모르는 파일이 하나라도 있을 때 아무것도 고르지 않는다.
procedure PickWorking(const Dir, Folder, Shapes: String; var Group, Keys: String);
var
  Find: TFindRec;
  Head: AnsiString;
  Marked, Known: Boolean;
begin
  Group := '';
  Keys := '';
  Marked := Bytes(Dir + '\' + Folder + '\noseout-working', 0, 100) = 'NoseOut working folder'#10;
  if not Marked and not OnlyHas(Dir + '\' + Folder, 'noseout-working|' + Shapes) then
    Exit;
  if FindFirst(Dir + '\' + Folder + '\*', Find) then
    try
      repeat
        if (Find.Attributes and (FILE_ATTRIBUTE_DIRECTORY or $400)) <> 0 then
          Continue;
        Head := Bytes(Dir + '\' + Folder + '\' + Find.Name, 0, 16);
        if Find.Name = 'noseout-working' then
          Known := Marked or (Head = '')
        else
          Known := FitsAny(Find.Name, Shapes) and ((Marked and (Head = '')) or Starts(Head, 'RIFF') or StartsBytes(Head, 'FFD8FF') or StartsBytes(Head, '89504E47'));
        if Known then begin
          Group := Group + '|' + Folder + '\' + Find.Name;
          Keys := Keys + '|' + MarkOf(Dir + '\' + Folder + '\' + Find.Name);
        end else if not Marked then begin
          Group := '';
          Break;
        end;
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
  Group := Copy(Group, 2, Length(Group));
  Keys := Copy(Keys, 2, Length(Keys));
end;

// 설정 폴더에서 앱이 만든 것으로 확인된 파일을 묶음마다 한 줄로(이름을 |로 나눠) 모은다. Marks는 같은 차례다.
// 돌려주는 값은 색인이나 설정이 있는가이다. 기록(app.log)만 있는 것은 아니다.
function FindSettings(const Dir: String; const Groups, Marks: TStringList): Boolean;
var
  Find: TFindRec;
  Folders, Names: TStringList;
  Kinds, Shapes: TArrayOfString;
  Group, Keys, Last, Kind, Mark: String;
  Certain: Boolean;
  I, K: Integer;
begin
  Groups.Clear;
  Marks.Clear;
  Result := False;
  Certain := False;
  Folders := TStringList.Create;
  Names := TStringList.Create;
  try
    Kinds := StringSplit(DataFiles, ['|'], stAll);
    for K := 0 to GetArrayLength(Kinds) - 1 do
      if FindFirst(Dir + '\*', Find) then
        try
          repeat
            if ((Find.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0) and Fits(Find.Name, Kinds[K]) then begin
              Mark := MarkOf(Dir + '\' + Find.Name);
              if (Mark <> '') and IsMade(Dir, Lowercase(Find.Name), Certain) then begin
                Kind := Kinds[K];
                if Pos('.sqlite', Kind) > 0 then
                  Kind := Copy(Kind, 1, Pos('.sqlite', Kind))
                else
                  Kind := Find.Name;
                if Kind = Last then begin
                  Groups[Groups.Count - 1] := Groups[Groups.Count - 1] + '|' + Find.Name;
                  Marks[Marks.Count - 1] := Marks[Marks.Count - 1] + '|' + Mark;
                end else begin
                  Groups.Add(Find.Name);
                  Marks.Add(Mark);
                end;
                Last := Kind;
                Result := Result or (Pos('.sqlite', Kinds[K]) > 0) or (Kinds[K] = 'settings.json');
                Certain := Result or Certain or (Kinds[K] = 'erase-all.json');
              end;
            end;
          until not FindNext(Find);
        finally
          FindClose(Find);
        end;
    Kinds := ['audio', 'video', 'pdf', 'check'];
    Shapes := ['<h32>.wav', '<h32>.wav|frame-<h32>-<d6>.jpg|end-frame-<h32>-<d6>.jpg|frame-<h32>-whole-<d6>.jpg|end-frame-<h32>-whole-<d6>.jpg|late-frame-<h32>-<d6>.jpg', 'page-<d1>.png', 'control.png|control.wav'];
    for K := 0 to GetArrayLength(Kinds) - 1 do begin
      ListFolders(Dir, 'noseout-' + Kinds[K] + '-<r8>', Folders);
      for I := 0 to Folders.Count - 1 do begin
        PickWorking(Dir, Folders[I], Shapes[K], Group, Keys);
        if Group <> '' then begin
          Groups.Add(Group);
          Marks.Add(Keys);
        end;
      end;
    end;
    PickRuntimeCopies(Dir, 'runtime', Groups, Marks);
  finally
    Folders.Free;
    Names.Free;
  end;
end;

function RemoveSettings(const Dir: String): Boolean;
var
  Groups, Marks, Paths, Keys: TStringList;
  Parts: TArrayOfString;
  Ours: Boolean;
  I, K: Integer;
begin
  Result := True;
  Groups := TStringList.Create;
  Marks := TStringList.Create;
  Paths := TStringList.Create;
  Keys := TStringList.Create;
  try
    Ours := FindSettings(Dir, Groups, Marks);
    for I := 0 to Groups.Count - 1 do begin
      Paths.Clear;
      Keys.Clear;
      Parts := StringSplit(Groups[I], ['|'], stAll);
      for K := 0 to GetArrayLength(Parts) - 1 do
        Paths.Add(Parts[K]);
      Parts := StringSplit(Marks[I], ['|'], stAll);
      for K := 0 to GetArrayLength(Parts) - 1 do
        Keys.Add(Parts[K]);
      Result := DeleteTogether(Dir, Paths, Keys) and Result;     // 표: 설정과 색인
    end;
    // 만들자마자 꺼져 비어 있는 임시 폴더
    if Ours then begin
      ListFolders(Dir, WorkingFolders, Paths);
      for I := 0 to Paths.Count - 1 do
        RemoveEmpty(Dir + '\' + Paths[I]);
    end;
  finally
    Groups.Free;
    Marks.Free;
    Paths.Free;
    Keys.Free;
  end;
  RemoveEmpty(Dir + '\runtime');
  RemoveEmpty(Dir);
end;

// 예전 이름의 폴더에서 옮겨 오다 꺼져 설정 폴더 옆에 남은 복사본. 그 안에도 색인이 들어 있다.
procedure ListHalfMoved(const Folders: TStringList);
var
  I: Integer;
begin
  ListFolders(ExtractFileDir(DataDir), ExtractFileName(DataDir) + HalfMoved, Folders);
  for I := 0 to Folders.Count - 1 do
    Folders[I] := ExtractFileDir(DataDir) + '\' + Folders[I];
end;

// 지우고 나면 폴더에 무엇이 남는가. 하나라도 남으면 폴더가 없어지지 않는다.
function KeepsSomething(const Dir, Folder: String; const Groups: TStringList): Boolean;
var
  Find: TFindRec;
  I: Integer;
  Ours: Boolean;
begin
  Result := False;
  if FindFirst(Dir + '\' + Folder + '*', Find) then
    try
      repeat
        if (Find.Name = '.') or (Find.Name = '..') then
          Continue;
        if IsFolder(Find, Dir + '\' + Folder + Find.Name) then
          Result := IsEmpty(Dir + '\' + Folder + Find.Name) and not FitsAny(Folder + Find.Name, 'runtime|' + WorkingFolders) or
            KeepsSomething(Dir, Folder + Find.Name + '\', Groups)
        else begin
          Ours := False;
          for I := 0 to Groups.Count - 1 do
            Ours := Ours or (Pos('|' + Folder + Find.Name + '|', '|' + Groups[I] + '|') > 0);
          Result := not Ours;
        end;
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
  Tell('설정과 읽은 내용은 지우지 않았습니다', '설정 폴더가 다른 곳으로 연결되어 있어 그곳의 파일은 하나도 지우지 않았습니다. ' +
    '필요 없으면 실제 폴더를 열어 확인한 뒤 직접 지우세요.'#13#10#13#10 + LinkText(DataDir));
end;

var
  EraseChoice: TNewRadioButton;
  OldCheck: TNewCheckBox;
  GoButton, StopButton: TNewButton;

// 지우기를 고른 채 Enter를 눌러 지나치지 않게, 지울 것이 하나라도 골라져 있으면 [취소]가 기본 단추다.
procedure ChoiceChanged(Sender: TObject);
var
  Erasing: Boolean;
begin
  Erasing := (EraseChoice <> nil) and EraseChoice.Checked;
  if (OldCheck <> nil) and (EraseChoice <> nil) then begin
    OldCheck.Enabled := Erasing;
    if not Erasing then
      OldCheck.Checked := False;
  end;
  Erasing := Erasing or ((OldCheck <> nil) and OldCheck.Checked);
  if StopButton <> nil then begin
    GoButton.Default := not Erasing;
    StopButton.Default := Erasing;
  end;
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

// 설정과 색인을 남길지 묻는다. 앱이 만든 것으로 확인되어 실제로 지울 것이 있을 때만 그것을 묻는다.
// 예전 이름으로 쓰던 폴더도 거기에 앱의 색인이나 설정이 있는 사람에게만 묻고 처음에는 꺼 둔다.
// 설정 폴더가 연결이면 지울 수 있는 것처럼 묻지 않고, 지우지 않는다고 처음부터 알린다.
procedure AskAboutData;
var
  Form: TSetupForm;
  KeepChoice: TNewRadioButton;
  Groups, OldGroups, Marks: TStringList;
  Linked, Own, Old, OldLinked, Returns: Boolean;
  Y, W, Left: Integer;
  Size: Int64;
  Title, Text, Parts: String;
begin
  RemoveData := HasSwitch('/REMOVEDATA');
#ifdef Testing
  RemoveOld := RemoveData and HasSwitch('/TESTREMOVEOLD');
#endif
  if RemoveData or UninstallSilent then
    Exit;
  Groups := TStringList.Create;
  OldGroups := TStringList.Create;
  Marks := TStringList.Create;
  try
    Linked := IsLink(DataDir);
    if not Linked then
      FindSettings(DataDir, Groups, Marks);
    Own := Groups.Count > 0;
    Old := FindSettings(OldDataDir, OldGroups, Marks);
    OldLinked := Old and IsLink(OldDataDir);
    Old := Old and not OldLinked;
    // 앱은 설정 폴더가 없을 때만 예전 폴더에서 옮겨 온다(paths.py). 남는 것이 있으면 폴더가 없어지지 않아 예전 것은 돌아오지 않는다.
    if Linked then
      Returns := RealPath(DataDir) = ''
    else
      Returns := not DirExists(DataDir) or (Own and not KeepsSomething(DataDir, '', Groups));
    Parts := PartsText;
  finally
    Groups.Free;
    OldGroups.Free;
    Marks.Free;
  end;
  if not (Linked or Own or Old or (Parts <> '')) then
    Exit;
  Form := CreateCustomForm(ScaleX(460), ScaleY(300), False, True);
  Form.ClientWidth := ScaleX(460);      // 만들 때 적은 너비는 화면 배율만큼 한 번 더 늘어난다
  try
    Form.Caption := SetupMessage(msgUninstallAppTitle);
    Left := ScaleX(20);
    if Own then
      Title := '설정과 읽은 내용을 남길까요?'
    else if Linked then
      Title := '설정과 읽은 내용은 지우지 않습니다'
    else if Old then
      Title := '예전 이름({#OldName})으로 쓰던 설정과 읽은 내용이 남아 있습니다'
    else
      Title := '받은 부품도 함께 지워집니다';
    Y := AddText(Form, Title, Left, ScaleY(18));
    TNewStaticText(Form.Controls[0]).Font.Style := [fsBold];
    Y := Y + ScaleY(6);
    if Own then begin
      Y := AddText(Form, '읽은 내용은 {#AppName}이 빨리 찾으려고 내 파일에서 미리 읽어 둔 것입니다. 어느 쪽을 골라도 내 파일은 그대로입니다.', Left, Y);
      KeepChoice := AddChoice(Form, '남기기(&K)', Y + ScaleY(14));
      KeepChoice.Checked := True;
      Y := AddText(Form, '다시 설치하면 이어서 씁니다.', ScaleX(38), KeepChoice.Top + KeepChoice.Height);
      EraseChoice := AddChoice(Form, '지우기(&D)', Y + ScaleY(10));
      EraseChoice.TabOrder := KeepChoice.TabOrder + 1;      // 화살표를 누르면 사이의 글이 아니라 다음 항목으로 간다
      Text := '다시 설치하면 검색할 폴더를 다시 고르고, 파일도 처음부터 읽어야 합니다.';
      if (Old or OldLinked) and Returns then
        Text := '지금 쓰는 설정과 읽은 내용, 기록 파일을 지웁니다.';
      Y := AddText(Form, Text, ScaleX(38), EraseChoice.Top + EraseChoice.Height);
      Left := ScaleX(38);
    end else if Linked then begin
      Log('설정과 읽은 내용은 지우지 않습니다: ' + LinkText(DataDir));
      Y := AddText(Form, '설정과 읽은 내용이 든 폴더가 다른 곳으로 연결되어 있어, {#AppName}을 제거해도 그곳의 파일은 그대로 남습니다. ' +
        '필요 없으면 제거한 뒤 실제 폴더를 열어 확인하고 직접 지우세요.'#13#10#13#10 + LinkText(DataDir), Left, Y);
    end;
    if Old or OldLinked then begin
      if Returns then
        Text := '남겨 두면 다시 설치했을 때 예전 설정과 읽은 내용이 돌아옵니다.'
      else
        Text := '남겨 두어도 다시 설치한 {#AppName}은 읽지 않습니다. 지금 설정 폴더가 남아 있으면 예전 것을 가져오지 않기 때문입니다.';
      if OldLinked then begin
        if Own or Linked or (Parts <> '') then
          Y := AddText(Form, '예전 이름({#OldName})으로 쓰던 설정과 읽은 내용은 폴더가 다른 곳으로 연결되어 있어 지우지 않습니다. ' + Text +
            ' 필요 없으면 직접 지우세요.'#13#10 + LinkText(OldDataDir), Left, Y + ScaleY(8));
      end else begin
        OldCheck := TNewCheckBox.Create(Form);
        OldCheck.Parent := Form;
        OldCheck.Caption := '예전 이름({#OldName})으로 쓰던 설정과 읽은 내용도 지우기(&O)';
        if not Own then
          OldCheck.Caption := '예전 이름({#OldName})으로 쓰던 설정과 읽은 내용 지우기(&O)';
        OldCheck.Left := Left;
        OldCheck.Top := Y + ScaleY(10);
        OldCheck.Width := Form.ClientWidth - Left - ScaleX(20);
        OldCheck.Height := ScaleY(20);
        OldCheck.Enabled := not Own;
        OldCheck.OnClick := @ChoiceChanged;
        Y := AddText(Form, Text, Left + ScaleX(18), OldCheck.Top + OldCheck.Height);
        if not Own then
          Y := AddText(Form, '있는 곳: ' + OldDataDir, Left + ScaleX(18), Y + ScaleY(4));
      end;
    end;
    if Own then begin
      Size := FolderBytes(DataDir);
      if Size < 1048576 then
        Text := '1MB 미만'
      else if Size < 1073741824 then
        Text := IntToStr(Size div 1048576) + 'MB'
      else
        Text := Gigabytes(Size, True);
      Y := AddText(Form, '있는 곳: ' + DataDir + ' (' + Text + ')', ScaleX(20), Y + ScaleY(16));
    end;
    if Parts <> '' then begin
      if Own then
        Parts := '어느 쪽을 골라도 ' + Parts;
      Y := AddText(Form, Parts, ScaleX(20), Y + ScaleY(8));
    end;

    GoButton := TNewButton.Create(Form);
    GoButton.Parent := Form;
    GoButton.Caption := '제거(&R)';
    GoButton.ModalResult := mrOk;
    StopButton := TNewButton.Create(Form);
    StopButton.Parent := Form;
    StopButton.Caption := SetupMessage(msgButtonCancel);
    StopButton.ModalResult := mrCancel;
    StopButton.Cancel := True;
    ChoiceChanged(nil);
    W := Form.CalculateButtonWidth([GoButton.Caption, StopButton.Caption]);
    GoButton.SetBounds(Form.ClientWidth - ScaleX(26) - 2 * W, Y + ScaleY(20), W, ScaleY(23));
    StopButton.SetBounds(Form.ClientWidth - ScaleX(20) - W, GoButton.Top, W, ScaleY(23));
    Form.ClientHeight := GoButton.Top + GoButton.Height + ScaleY(14);
    if Own then
      Form.ActiveControl := KeepChoice
    else if OldCheck <> nil then
      Form.ActiveControl := OldCheck
    else
      Form.ActiveControl := GoButton;
    Form.FlipAndCenterIfNeeded(False, nil, False);
    if Form.ShowModal <> mrOk then
      Abort;
    RemoveData := Own and EraseChoice.Checked;
    RemoveOld := (OldCheck <> nil) and OldCheck.Checked;
  finally
    EraseChoice := nil;
    OldCheck := nil;
    GoButton := nil;
    StopButton := nil;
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
  Copies: TStringList;
  I: Integer;
begin
  if HasFiles(AppDir) and (Pos(#10 + AppDir + #13, ToldLeft + #13) = 0) then
    Folders := #13#10 + AppDir;
  if RemoveData and not IsLink(DataDir) and HasFiles(DataDir) and (Pos(#10 + DataDir + #13, ToldLeft + #13) = 0) then
    Folders := Folders + #13#10 + DataDir;
  if RemoveOld and not IsLink(OldDataDir) and HasFiles(OldDataDir) and (Pos(#10 + OldDataDir + #13, ToldLeft + #13) = 0) then
    Folders := Folders + #13#10 + OldDataDir;
  if RemoveData and not IsLink(DataDir) then begin
    Copies := TStringList.Create;
    ListHalfMoved(Copies);
    for I := 0 to Copies.Count - 1 do
      if HasFiles(Copies[I]) and (Pos(#10 + Copies[I] + #13, ToldLeft + #13) = 0) then
        Folders := Folders + #13#10 + Copies[I];
    Copies.Free;
  end;
  if Folders = '' then
    Exit;
  Log('남긴 파일이 있음:' + Folders);
  if not UninstallSilent then
    TaskDialogMsgBox('남겨 둔 파일이 있습니다', '직접 넣었거나 내용을 바꾼 파일은 지우지 않았습니다. 필요 없으면 아래 폴더를 열어 확인한 뒤 직접 지우세요.'#13#10 + Folders,
      mbInformation, MB_OK, ['확인'], 0);
end;

const
  RemoveReason = '제거하려면 {#AppName}을 닫아야 합니다.';
  RemoveKept = '[취소]를 누르면 제거하지 않고 그대로 둡니다.';

// 기다리는 동안 무엇을 기다리는지 막대 아래에 보인다.
procedure InitializeUninstallProgressForm;
begin
  WaitedFile := TNewStaticText.Create(UninstallProgressForm);
  WaitedFile.Parent := UninstallProgressForm.InstallingPage;
  WaitedFile.AutoSize := False;
  WaitedFile.WordWrap := True;
  WaitedFile.ShowAccelChar := False;
  WaitedFile.Left := UninstallProgressForm.ProgressBar.Left;
  WaitedFile.Top := UninstallProgressForm.ProgressBar.Top + UninstallProgressForm.ProgressBar.Height + ScaleY(10);
  WaitedFile.Width := UninstallProgressForm.ProgressBar.Width;
  WaitedFile.Height := ScaleY(48);
end;

// 설치한 앱 파일을 지운다. 실행 파일은 잡아 둔 채로 확인하고 가장 먼저 지운다. 바로 지울 수 없으면 나머지를 지우는 동안에도 잡고 있어 켤 수 없다.
function RemoveProgram(const Paths, Sums: TStringList): Boolean;
var
  Names, Marks: TStringList;
  Stamped: String;
  I: Integer;
begin
  Names := TStringList.Create;
  Marks := TStringList.Create;
  try
    I := Paths.IndexOf('{#AppExe}');
    if (I >= 0) and (Holding <> 0) then begin
      Names.Add(Paths[I]);
      Marks.Add(KeyOf(Holding, True));
      Stamped := Copy(Sums[I], Pos('|', Sums[I]) + 1, 1000);
      // 크기와 고친 시각이 그대로이거나 내용이 그대로여야 한다(IsIntact와 같다)
      if not SameSize(Marks[0], Sums[I]) or
         ((Copy(Stamped, 65, 1000) <> '|' + Stamp(AppDir + '\' + Paths[I])) and (HeldSHA256 <> Copy(Stamped, 1, 64))) then begin
        Names.Clear;
        Marks.Clear;
      end;
      Paths.Delete(I);
      Sums.Delete(I);
    end;
    PickRuntimeCopies(AppDir, '{#RuntimeFolder}', Names, Marks);
    Result := PickIntact(AppDir, Paths, Sums, Names, Marks);
    Result := DeleteFiles(AppDir, Names, Marks) and Result;     // 표: 설치한 앱 파일과 런타임 사본
    LetGo;
    for I := 0 to Paths.Count - 1 do
      RemoveEmptyParents(AppDir, Paths[I]);
    RemoveEmpty(AppDir + '\{#RuntimeFolder}');
    RemoveEmpty(AppDir + '\_internal');
  finally
    Names.Free;
    Marks.Free;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Paths, Sums: TStringList;
  Version, Left, Mark: String;
  Clean: Boolean;
  I: Integer;
begin
  if CurUninstallStep = usAppMutexCheck then begin
    if not EnsureClosed(RemoveReason, UninstallSilent) then
      Abort;
    AskAboutData;
    // 묻는 동안 앱을 켰을 수 있다.
    if not CloseAndHold(RemoveReason, RemoveKept, UninstallSilent) then
      Abort;
    // 끊긴 설치가 남긴 것도 함께 지운다. 바꾸던 중이었다면 먼저 되돌려야 사용자 파일을 가려낼 수 있다. 되돌리면서 놓은 실행 파일은 다시 잡는다.
    Updating := True;
    Interrupted := HasMark(AppDir);
    Cleaned := True;
    if Interrupted then begin
      Cleaned := CleanInterrupted and not HasMark(AppDir);
      if not CloseAndHold(RemoveReason, RemoveKept, UninstallSilent) then
        Abort;
    end;
  end else if CurUninstallStep = usUninstall then begin
    Allow(RetrySeconds);
    RemoveStartup;
    Clean := Cleaned;
    CleanUninstaller;
    Clean := RemoveDownloads and Clean;
    Paths := TStringList.Create;
    Sums := TStringList.Create;
    try
      Mark := MarkOf(AppDir + '\{#ListFile}');
      if ReadList(AppDir + '\{#ListFile}', Paths, Sums, Version) then begin
        Clean := RemoveProgram(Paths, Sums) and Clean;
        // 못 지운 것이 있으면 목록도 남긴다. 그래야 다음 설치나 제거가 우리 파일인 것을 안다.
        if Clean then
          DeleteOne(AppDir, '{#ListFile}', Mark);     // 표: 설치 목록
      end else begin
        // 앱을 손으로 지운 뒤다. 제거 프로그램 말고 남은 것이 있으면 알린다.
        ScanUnits(Paths, AppDir);
        Clean := Clean and (Paths.Count <= 1);
      end;
    finally
      LetGo;
      Paths.Free;
      Sums.Free;
    end;
    if not Clean then
      Left := #13#10 + AppDir;
    if RemoveData and IsLink(DataDir) then
      TellLinkedSettings
    else if RemoveData and not RemoveSettings(DataDir) then
      Left := Left + #13#10 + DataDir;
    if RemoveData and not IsLink(DataDir) then begin
      Paths := TStringList.Create;
      ListHalfMoved(Paths);
      for I := 0 to Paths.Count - 1 do
        if not RemoveSettings(Paths[I]) then
          Left := Left + #13#10 + Paths[I];
      Paths.Free;
    end;
    if RemoveOld and not RemoveOldSettings then
      Left := Left + #13#10 + OldDataDir;
    ToldLeft := Left;
    if Left <> '' then
      Tell('지우지 못한 파일이 있습니다', '다른 프로그램이 쓰고 있거나 무엇인지 알 수 없는 파일이 남았습니다. 읽은 내용은 딸린 파일 하나라도 쓰고 있으면 함께 남깁니다. ' +
        'Windows를 다시 시작한 뒤 아래 폴더를 열어 필요 없는 것을 직접 지우세요.'#13#10 + Left);
  end else if CurUninstallStep = usPostUninstall then begin
    WaitedFile := nil;        // 진행 화면은 이미 닫혔다. 여기서부터는 기다리는 것을 보이지 않는다
    // Inno는 제거 프로그램 자신을 3초쯤만 지워 본다. PC가 바쁘거나 백신이 검사하는 동안에는 모자라서 더 해 본다.
    Allow({#UninstallerSeconds});
    while not DeleteMarked(ExpandConstant('{uninstallexe}'), UninstallerMark) do     // 표: 제거 프로그램 자신
      if not Wait(ExpandConstant('{uninstallexe}')) then begin
        // 사용자가 넣은 파일이 남은 것처럼 알리지 않는다
        if Pos(#10 + AppDir + #13, ToldLeft + #13) = 0 then
          Tell('지우지 못한 파일이 있습니다', '제거 프로그램(uninstall\' + ExtractFileName(ExpandConstant('{uninstallexe}')) +
            ')을 다른 프로그램이 쓰고 있어 남았습니다. Windows를 다시 시작한 뒤 아래 폴더를 열어 필요 없는 것을 직접 지우세요.'#13#10#13#10 + AppDir);
        ToldLeft := ToldLeft + #13#10 + AppDir;
        Break;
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
  Allow(RetrySeconds);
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
