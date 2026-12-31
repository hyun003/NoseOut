param(
    [string]$AppRoot = '',
    [string]$EngineArchivePath = '',
    [string]$ModelPath = ''
)

$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1은 진행 막대를 그리느라 큰 파일을 몇 배 느리게 받는다.
$ProgressPreference = 'SilentlyContinue'
function Get-NoseOutSha256([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
    finally { $algorithm.Dispose(); $stream.Dispose() }
}
function Get-NoseOutFile([string]$Local, [string]$Url, [string]$HostName, [string]$Prefix, [string]$Target, [string]$Sha256) {
    if ($Local) {
        Copy-Item -LiteralPath $Local -Destination $Target
    } else {
        $uri = [Uri]$Url
        if ($uri.Scheme -ne 'https' -or $uri.Host -ne $HostName -or -not $uri.AbsolutePath.StartsWith($Prefix)) {
            throw '허용한 공식 다운로드 주소가 아닙니다.'
        }
        Invoke-WebRequest -Uri $uri.AbsoluteUri -OutFile $Target -UseBasicParsing
    }
    if ((Get-NoseOutSha256 $Target) -ne $Sha256) {
        throw '다운로드 파일의 해시가 다릅니다. 설치하지 않았습니다.'
    }
}
function Test-NoseOutEngine([string]$Folder, $Engine) {
    foreach ($library in $Engine.libraries) {
        $path = Join-Path $Folder $library.file
        if (-not (Test-Path -LiteralPath $path) -or (Get-NoseOutSha256 $path) -ne $library.sha256) { return $false }
    }
    foreach ($license in $Engine.licenses) {
        if (-not (Test-Path -LiteralPath (Join-Path $Folder $license))) { return $false }
    }
    # 목록에 없는 DLL이 있으면 앱도 이 폴더를 쓰지 않는다.
    return @(Get-ChildItem -LiteralPath $Folder -Filter '*.dll' -File).Count -eq @($Engine.libraries).Count
}

if (-not $AppRoot) {
    $AppRoot = if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'transcribe-download.json')) {
        $PSScriptRoot
    } else { Split-Path -Parent $PSScriptRoot }
}
$AppRoot = [IO.Path]::GetFullPath($AppRoot)
$manifestPath = Join-Path $PSScriptRoot 'transcribe-download.json'
if (-not (Test-Path -LiteralPath $manifestPath)) {
    $manifestPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'licenses/transcribe-download.json'
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$engine = $manifest.engine
$model = $manifest.model
$engineTarget = Join-Path $AppRoot ('vendor/transcribe/' + $engine.folder)
$modelTarget = Join-Path $AppRoot ('models/' + $model.file)

$needEngine = -not (Test-Path -LiteralPath $engineTarget)
if (-not $needEngine -and -not (Test-NoseOutEngine $engineTarget $engine)) {
    throw '받아쓰기 엔진 폴더가 이미 있지만 내용이 다릅니다. 덮어쓰지 않았습니다. 그 폴더를 옮기거나 지운 뒤 다시 실행하세요.'
}
$needModel = -not (Test-Path -LiteralPath $modelTarget)
if (-not $needModel -and (Get-NoseOutSha256 $modelTarget) -ne $model.sha256) {
    throw '받아쓰기 모델 파일이 이미 있지만 내용이 다릅니다. 덮어쓰지 않았습니다. 그 파일을 옮기거나 지운 뒤 다시 실행하세요.'
}
if (-not $needEngine -and -not $needModel) {
    Write-Host '받아쓰기 엔진과 모델이 이미 있습니다.'
    return
}

Write-Host '받아쓰기에 쓰는 엔진(약 18 MB)과 모델(약 528 MB)을 각 배포처에서 따로 받습니다. 몇 분 걸릴 수 있습니다.'
Write-Host '받은 프로그램을 자동으로 실행하거나 시스템 설정을 바꾸지 않습니다.'
Write-Host ('라이선스: ' + $engine.name + ' ' + $engine.license + ' / ' + $model.name + ' ' + $model.license)
$temporary = Join-Path $AppRoot ('.transcribe-download-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temporary | Out-Null
try {
    if ($needEngine) {
        $archive = Join-Path $temporary 'engine.tar.gz'
        Get-NoseOutFile $EngineArchivePath $engine.url 'github.com' '/handy-computer/transcribe.cpp/releases/download/' $archive $engine.sha256
        New-Item -ItemType Directory -Path (Join-Path $temporary 'expanded') | Out-Null
        # 목록에 있는 파일만 이름을 대고 꺼낸다. Windows에 든 tar를 절대 경로로 실행한다.
        $tar = Join-Path ([Environment]::SystemDirectory) 'tar.exe'
        $members = @($engine.libraries | ForEach-Object { $engine.archive_root + '/' + $_.file }) +
                   @($engine.licenses | ForEach-Object { $engine.archive_root + '/' + $_ })
        Push-Location -LiteralPath $temporary
        try { & $tar -xzf 'engine.tar.gz' -C 'expanded' $members }
        finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw '엔진 압축 파일을 풀지 못했습니다.' }
        $source = Join-Path $temporary ('expanded/' + $engine.archive_root)
        if (-not (Test-NoseOutEngine $source $engine)) { throw '압축을 푼 엔진 파일의 해시가 다릅니다.' }
    }
    if ($needModel) {
        $downloaded = Join-Path $temporary 'model.gguf'
        Get-NoseOutFile $ModelPath $model.url 'huggingface.co' '/minpeter/koasr-nano-450m-gguf/resolve/' $downloaded $model.sha256
    }
    # 둘 다 확인한 뒤에 옮긴다. 같은 드라이브라 이름만 바뀐다.
    if ($needEngine) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $engineTarget) -Force | Out-Null
        if (Test-Path -LiteralPath $engineTarget) { throw '대상 폴더가 생겨 설치를 중단했습니다.' }
        Move-Item -LiteralPath $source -Destination $engineTarget
    }
    if ($needModel) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $modelTarget) -Force | Out-Null
        if (Test-Path -LiteralPath $modelTarget) { throw '대상 파일이 생겨 설치를 중단했습니다.' }
        Move-Item -LiteralPath $downloaded -Destination $modelTarget
    }
    Write-Host '완료했습니다. NoseOut을 다시 시작하면 영상과 녹음에서 말한 내용을 받아쓰기 시작합니다. FFmpeg도 있어야 합니다.'
} finally {
    # 삭제 대상은 이 실행이 만든, 앱 폴더 바로 아래의 고유한 임시 폴더 하나뿐이다.
    $resolvedTemporary = [IO.Path]::GetFullPath($temporary)
    if ((Split-Path -Parent $resolvedTemporary) -ne $AppRoot -or
        -not (Split-Path -Leaf $resolvedTemporary).StartsWith('.transcribe-download-')) {
        throw '임시 폴더 경로 검사에 실패해 정리하지 않았습니다.'
    }
    if (Test-Path -LiteralPath $resolvedTemporary) {
        Remove-Item -LiteralPath $resolvedTemporary -Recurse -Force
    }
}
