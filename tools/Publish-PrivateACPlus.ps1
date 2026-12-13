[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][string]$PublicBuildDir,
  [Parameter(Mandatory=$true)][string]$WorkDir,
  [switch]$NightwitchPreview,
  [ValidateRange(1,65535)][int]$BuildRevision=1
)

$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '..')).ProviderPath
$baseline=(Resolve-Path -LiteralPath $PublicBuildDir).ProviderPath
if(Test-Path -LiteralPath $WorkDir){throw 'Select a new private work directory.'}
$python=Join-Path $baseline 'publish\pyembed\python.exe'
$composer=Join-Path $repo 'tools\compose_private_acplus.py'
$variantArgs=@()
$variantBuild=@()
if($NightwitchPreview){
 $variantArgs=@('--nightwitch-preview')
 $variantBuild=@('-p:AscentPrivateACPlus=true')
}
& $python -I $composer stage @variantArgs --baseline $baseline --output $WorkDir
if($LASTEXITCODE -ne 0){throw 'Private AC+ staging failed'}
$WorkDir=(Get-Item -LiteralPath $WorkDir).FullName
$source=Join-Path $WorkDir 'source'
$publish=Join-Path $WorkDir 'publish'
$version=(Get-Content -LiteralPath (Join-Path $source 'release\public-payload.json') -Raw |
    ConvertFrom-Json).version
$fileVersion=$version+'.'+$BuildRevision
$baseVersion=(Get-Item -LiteralPath (Join-Path $baseline 'publish\AscentControl.dll')).VersionInfo.FileVersion
if($baseVersion -ne $fileVersion){throw 'Build revision must match the verified public base'}
$env:MSBUILDDISABLENODEREUSE='1'
$env:DOTNET_CLI_USE_MSBUILD_SERVER='0'
$env:TEMP=Join-Path $WorkDir 'temp';$env:TMP=$env:TEMP
New-Item -ItemType Directory -Path $env:TEMP|Out-Null
$project=Join-Path $source 'src\Ascent.Desktop\Ascent.Desktop.csproj'
Push-Location $source
try{
 & dotnet publish $project @variantBuild -c Release -r win-x64 --self-contained true -o $publish "-p:AscentFileVersion=$fileVersion" "-p:BaseOutputPath=$WorkDir\bin\" "-p:BaseIntermediateOutputPath=$WorkDir\obj\" "-p:DirectoryBuildTargetsPath=$source\tools\PreservedBuildOutputs.targets" "-p:PathMap=$WorkDir=/ascent-build" -p:NuGetAudit=false -p:UseSharedCompilation=false -p:ContinuousIntegrationBuild=true -m:1
 if($LASTEXITCODE -ne 0){throw 'Private AC+ publish failed'}
 [IO.File]::WriteAllText((Join-Path $publish 'ascent_edition.txt'),'acplus')
 & $python -I $composer verify @variantArgs --baseline $baseline --output $WorkDir
 if($LASTEXITCODE -ne 0){throw 'Private AC+ payload verification failed'}
 if((Get-Item -LiteralPath (Join-Path $publish 'AscentControl.dll')).VersionInfo.FileVersion -ne $fileVersion){throw 'Private desktop file version differs from the verified base'}
 Write-Host 'Private AC+ publish verified. Installer authoring skipped.'
}finally{
 Pop-Location
}
