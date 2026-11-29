param(
 [Parameter(Mandatory=$true)][string]$Baseline,
 [Parameter(Mandatory=$true)][string]$PrivateWork,
 [Parameter(Mandatory=$true)][string]$PrivateSource,
 [Parameter(Mandatory=$true)][string]$OutputDir,
 [Parameter(Mandatory=$true)][string]$SharedCommit,
 [Parameter(Mandatory=$true)][string]$PrivateCommit,
 [ValidateRange(1,65535)][int]$BuildRevision
)
$ErrorActionPreference='Stop'
if(Test-Path -LiteralPath $OutputDir){throw 'Choose a fresh private output directory'}
$source=Join-Path $PrivateWork 'source'
$publish=Join-Path $PrivateWork 'publish'
$python=Join-Path $Baseline 'publish\pyembed\python.exe'
$composer=Join-Path $PrivateSource 'tools\compose_private_acplus.py'
$version=(Get-Content -LiteralPath (Join-Path $source 'release\public-payload.json') -Raw|ConvertFrom-Json).version
$fileVersion=(Get-Item -LiteralPath (Join-Path $publish 'AscentControl.dll')).VersionInfo.FileVersion
if($fileVersion -ne ($version+'.'+$BuildRevision)){throw 'Private installer file revision differs'}
& $python -I -B $composer verify --baseline $Baseline --output $PrivateWork
if($LASTEXITCODE -ne 0){throw 'Private publish verification failed before MSI authoring'}
$msi=Join-Path $PrivateWork ('AscentControlPlus-'+$version+'-x64.msi')
Push-Location $source
try{
 & dotnet tool restore
 if($LASTEXITCODE -ne 0){throw 'Pinned WiX tool restore failed'}
 & dotnet tool run wix build (Join-Path $source 'installer\AscentControl.wxs') -arch x64 -d "PublishDir=$publish" -d "ProductVersion=$version" -o $msi
 if($LASTEXITCODE -ne 0){throw 'Private AC+ MSI authoring failed'}
}finally{Pop-Location}
$extract=Join-Path $PrivateWork 'extracted'
$log=Join-Path $PrivateWork 'administrative-extraction.log'
for($attempt=0;$attempt -lt 12;$attempt++){
 $process=Start-Process -FilePath 'msiexec.exe' -ArgumentList @('/a',('"'+$msi+'"'),'/qn',('TARGETDIR="'+$extract+'"'),('/L*v'),('"'+$log+'"')) -Wait -PassThru
 if($process.ExitCode -ne 1618){break}
 Start-Sleep -Seconds 5
}
if($process.ExitCode -ne 0){throw 'Private MSI administrative extraction failed'}
$executables=@(Get-ChildItem -LiteralPath $extract -Recurse -File -Filter 'AscentControl.exe')
if($executables.Count -ne 1){throw 'Expected exactly one extracted desktop executable'}
$payload=$executables[0].DirectoryName
$expected=(Get-FileHash -LiteralPath (Join-Path $PrivateWork 'private-publish.json') -Algorithm SHA256).Hash
& $python -I -B $composer verify --baseline $Baseline --output $PrivateWork --publish $payload
if($LASTEXITCODE -ne 0){throw 'Extracted private payload failed audit'}
if((Get-FileHash -LiteralPath (Join-Path $PrivateWork 'private-publish.json') -Algorithm SHA256).Hash -ne $expected){throw 'Extracted private files differ from the verified publish'}
New-Item -ItemType Directory -Path $OutputDir|Out-Null
$final=Join-Path $OutputDir (Split-Path -Leaf $msi)
Copy-Item -LiteralPath $msi -Destination $final
$record=[ordered]@{
 edition='acplus';source_commit=$SharedCommit;private_overlay_commit=$PrivateCommit
 version=$version;file_version=$fileVersion;msi=$final;bytes=(Get-Item -LiteralPath $final).Length
 sha256=(Get-FileHash -LiteralPath $final -Algorithm SHA256).Hash.ToLowerInvariant()
 verified_payload_files=@(Get-ChildItem -LiteralPath $payload -Recurse -File).Count
 extracted_payload=$payload;work=$PrivateWork;installed=$false;hardware_executed=$false;signed=$false
}
$record|ConvertTo-Json|Set-Content -Encoding UTF8 (Join-Path $OutputDir 'private-msi-build-result-acplus.json')
$record|ConvertTo-Json -Compress
