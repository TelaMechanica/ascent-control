[CmdletBinding()]
param(
  [string]$OutputDir,
  [string]$WorkDir,
  # AC is the base product; AC+ (acplus) additionally exposes one-touch Service
  # Mode. Both editions share one MSI lineage (same ProductName and UpgradeCode in
  # installer\AscentControl.wxs); they differ by the edition stamp in the
  # payload and the MSI filename prefix. The ProductCode is auto-distinct per build.
  [ValidateSet('ac','acplus')][string]$Edition='ac',
  [string]$NativeArchive,
  [string]$CameraArchive,
  [string]$MaxUart2Archive,
  # Supplied separately by the private AC+ release builder. Never fetch
  # private assets into a public workflow or include them in the base edition.
  [string]$OwnshipArchive,
  [string]$C01TestImage,
  [string]$DependencyCache,
  [int]$BuildRevision=1,
  [switch]$PublishOnly
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '..')).ProviderPath
$ownshipPin='79fcf5c56a9c370fedbb88e71e04a1a8f5ec5df7dac431147d7f0a700937151c'
$ownshipRelative='services\ascent-ownship-max-1.0.0.zip'
if($OwnshipArchive){
 if($Edition -ne 'acplus'){throw 'Only AC+ can bundle the Ownship receiver service'}
 $OwnshipArchive=(Resolve-Path -LiteralPath $OwnshipArchive).ProviderPath
 if((Get-FileHash -LiteralPath $OwnshipArchive -Algorithm SHA256).Hash -ne $ownshipPin){throw 'Ownship input digest mismatch'}
}
function Test-OwnshipPayload([string]$Directory){
 $folder=Join-Path $Directory 'services'
 if(-not $OwnshipArchive){
  if(Test-Path -LiteralPath $folder){throw 'Unexpected service payload'}
  return
 }
 $item=Join-Path $Directory $ownshipRelative
 if(@(Get-ChildItem -LiteralPath $folder -Force).Count -ne 1 -or
    (Get-FileHash -LiteralPath $item -Algorithm SHA256).Hash -ne $ownshipPin){throw 'Ownship payload verification failed'}
}
$sourceCommit=$null
if(Test-Path -LiteralPath (Join-Path $repo '.git')){
 $trackedChanges=git -C $repo status --porcelain --untracked-files=no
 if($LASTEXITCODE -ne 0 -or $trackedChanges){throw 'Use a clean tracked source checkout for installer provenance'}
 $sourceCommit=git -C $repo rev-parse HEAD
 if($LASTEXITCODE -ne 0 -or $sourceCommit -cnotmatch '^[0-9a-f]{40}$'){throw 'Could not verify the installer source commit'}
}
$payloadSpec=Get-Content -LiteralPath (Join-Path $repo 'release\public-payload.json') -Raw|ConvertFrom-Json
foreach($required in @('python.exe','pythonw.exe','python312.zip','python312._pth')){
 if(-not $payloadSpec.dependencies.pyembed.PSObject.Properties[$required]){throw ('Embedded Python pin is missing: '+$required)}
}
if(-not $payloadSpec.dependencies.gstreamer.PSObject.Properties['bin/gstreamer-1.0-0.dll']){throw 'Pinned media runtime inventory is missing'}
$panelVerify=@()
if($C01TestImage){
 if($Edition -ne 'acplus' -or -not $OwnshipArchive){throw 'C01 qualification requires private AC+ with Ownship'}
 $C01TestImage=(Resolve-Path -LiteralPath $C01TestImage).ProviderPath
 $panelPin='0c40a8b304e60ba0ec65789881a54dff95d6138576eb0f6940767ccc1ff6042a'
 if((Get-FileHash -LiteralPath $C01TestImage -Algorithm SHA256).Hash -ne $panelPin){throw 'C01 template mismatch'}
 $panelVerify=@('--c01-test')
}
$version=$payloadSpec.version
if($payloadSpec.release_channel -eq 'internal-development'){throw 'Internal development source is not approved for an MSI release; complete the publication review first'}
if($BuildRevision -lt 1 -or $BuildRevision -gt 65535){throw 'BuildRevision must be between 1 and 65535'}
if(-not $OutputDir){$OutputDir=Join-Path $repo 'artifacts\release'}
if(-not $WorkDir){$WorkDir=Join-Path $env:TEMP ('ascent-public-'+[guid]::NewGuid().ToString('N'))}
if(Test-Path -LiteralPath $WorkDir){throw 'Select a fresh work directory; previous build evidence is preserved'}
New-Item -ItemType Directory -Path $WorkDir|Out-Null
# File enumeration expands Windows 8.3 aliases. Use that same canonical root
# before deriving relative inventory paths or compiler path mappings.
$WorkDir=(Get-Item -LiteralPath $WorkDir).FullName
$source=Join-Path $WorkDir 'source'
New-Item -ItemType Directory -Path $source|Out-Null
foreach($entry in $payloadSpec.source_files.PSObject.Properties){
 $from=Join-Path $repo $entry.Name
 if(-not(Test-Path -LiteralPath $from) -or (Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value){throw ('Source inventory mismatch: '+$entry.Name)}
 $to=Join-Path $source $entry.Name
 New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to)|Out-Null
 Copy-Item -LiteralPath $from -Destination $to
}
Copy-Item -LiteralPath (Join-Path $repo 'release\public-payload.json') -Destination (Join-Path $source 'release\public-payload.json')

# Reuse only explicitly pinned dependency files; never copy an installed AC tree.
foreach($name in @('pyembed','gstreamer')){
 $destination=Join-Path $source $name
 if($DependencyCache){
  foreach($entry in $payloadSpec.dependencies.$name.PSObject.Properties){
   if($name -eq 'pyembed' -and $entry.Name.StartsWith('serial/')){continue} # staged separately
   $metadata=Join-Path (Join-Path $source 'release\gstreamer-metadata') $entry.Name
   $from=if($name -eq 'gstreamer' -and (Test-Path -LiteralPath $metadata)){$metadata}else{Join-Path (Join-Path $DependencyCache $name) $entry.Name}
   if(-not(Test-Path -LiteralPath $from) -or (Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value){throw ('Dependency cache mismatch: '+$name+'/'+$entry.Name)}
   $to=Join-Path $destination $entry.Name
   New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to)|Out-Null
   Copy-Item -LiteralPath $from -Destination $to
  }
 }else{
  $script=if($name -eq 'pyembed'){'Stage-PythonRuntime.ps1'}else{'Stage-GStreamer.ps1'}
  & (Join-Path $source ('tools\'+$script)) -Destination $destination
  if($LASTEXITCODE -ne 0){throw ('Dependency staging failed: '+$name)}
 }
}
# Generated media metadata contains staging timestamps and serializer formatting.
# Ship reviewed, deterministic notices and source metadata; DLL/plugin hashes are
# independently checked below against the exact pinned dependency inventory.
$metadataRoot=Join-Path $source 'release\gstreamer-metadata'
foreach($file in Get-ChildItem -LiteralPath $metadataRoot -Recurse -File){
 $relative=$file.FullName.Substring($metadataRoot.Length+1)
 $destination=Join-Path (Join-Path $source 'gstreamer') $relative
 New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination)|Out-Null
 Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
}
$python=Join-Path $source 'pyembed\python.exe'
$staging=@('-I',(Join-Path $source 'tools\stage_public_inputs.py'),'--root',$source)
if($DependencyCache){
 $archives=Join-Path $DependencyCache '.stage\downloads'
 if(Test-Path -LiteralPath $archives){$staging+=@('--cache',$archives)}
}
if($NativeArchive){$staging+=@('--native-archive',(Resolve-Path -LiteralPath $NativeArchive).ProviderPath)}
if($CameraArchive){$staging+=@('--camera-archive',(Resolve-Path -LiteralPath $CameraArchive).ProviderPath)}
if($MaxUart2Archive){$staging+=@('--max-uart2-archive',(Resolve-Path -LiteralPath $MaxUart2Archive).ProviderPath)}
& $python @staging
if($LASTEXITCODE -ne 0){throw 'Public runtime input staging failed'}
& $python -IB -c "from pathlib import Path; import sys, serial; from serial.serialutil import SerialException; assert serial.VERSION == '3.5' and serial.Serial.__module__ == 'serial.serialwin32' and Path(serial.__file__).resolve().parent == Path(sys.executable).resolve().parent / 'serial'"
if($LASTEXITCODE -ne 0){throw 'Packaged Windows serial dependency unavailable'}
& $python -I (Join-Path $source 'tools\verify_public_build.py') --root $source --phase source
if($LASTEXITCODE -ne 0){throw 'Public source/package boundary verification failed'}

$env:MSBUILDDISABLENODEREUSE='1'
$env:DOTNET_CLI_USE_MSBUILD_SERVER='0'
$env:TEMP=Join-Path $WorkDir 'temp';$env:TMP=$env:TEMP
New-Item -ItemType Directory -Path $env:TEMP|Out-Null
$publish=Join-Path $WorkDir 'publish'
$project=Join-Path $source 'src\Ascent.Desktop\Ascent.Desktop.csproj'
$fileVersion=$version+'.'+$BuildRevision
Push-Location $source
try{
 & dotnet publish $project -c Release -r win-x64 --self-contained true -o $publish "-p:AscentFileVersion=$fileVersion" "-p:BaseOutputPath=$WorkDir\bin\" "-p:BaseIntermediateOutputPath=$WorkDir\obj\" "-p:DirectoryBuildTargetsPath=$source\tools\PreservedBuildOutputs.targets" "-p:PathMap=$WorkDir=/ascent-build" -p:NuGetAudit=false -p:UseSharedCompilation=false -p:ContinuousIntegrationBuild=true -m:1
 if($LASTEXITCODE -ne 0){throw 'Public desktop publish failed'}
 # Edition stamp at the install root (the backend reads ROOT.parent/ascent_edition.txt).
 # It sits beside runtime\, outside the hash-pinned runtime inventory, and is
 # suffix-safe for the public payload verifier. 'acplus' is what enables Service
 # Mode; an absent or unrecognised stamp fails safe to AC.
 [IO.File]::WriteAllText((Join-Path $publish 'ascent_edition.txt'),$Edition)
 if($OwnshipArchive){
  New-Item -ItemType Directory -Path (Join-Path $publish 'services')|Out-Null
  Copy-Item -LiteralPath $OwnshipArchive -Destination (Join-Path $publish $ownshipRelative)
 }
 if($C01TestImage){
  foreach($name in @('runtime/front_panel_firmware.py','runtime/panel_mapster.py','runtime/tracker_pairing.py')){
   $helper=Join-Path $repo $name
   if((Get-FileHash -LiteralPath $helper -Algorithm SHA256).Hash -ne $payloadSpec.panel_overlay_sources.$name){throw ('Panel helper mismatch: '+$name)}
   Copy-Item -LiteralPath $helper -Destination (Join-Path $publish $name)
  }
  New-Item -ItemType Directory -Path (Join-Path $publish 'runtime/panel-templates')|Out-Null
  Copy-Item -LiteralPath $C01TestImage -Destination (Join-Path $publish 'runtime/panel-templates/C01.bin')
  $panelZip=Join-Path (Split-Path -Parent $C01TestImage) 'ascent-panel-status-max.zip'
  if((Get-FileHash -LiteralPath $panelZip -Algorithm SHA256).Hash -ne '0d70927b3e7ddcdc34373d7da36c0d6d2a14f17d86d77ad78c4749ee767fbe76'){throw 'Panel service mismatch'}
  Copy-Item -LiteralPath $panelZip -Destination (Join-Path $publish 'runtime/panel-templates/ascent-panel-status-max.zip')
  [IO.File]::WriteAllText((Join-Path $publish 'ascent_c01_test.txt'),$panelPin)
 }
 Test-OwnshipPayload $publish
 & (Join-Path $publish 'pyembed\python.exe') -I (Join-Path $source 'tools\verify_public_build.py') --root $publish --reference $source --phase publish @panelVerify
 if($LASTEXITCODE -ne 0){throw 'Published public payload verification failed'}
 & (Join-Path $source 'tools\Test-GStreamerPayload.ps1') -StageDir (Join-Path $publish 'gstreamer')
 if($LASTEXITCODE -ne 0){throw 'Published media runtime validation failed'}
 if((Get-Item -LiteralPath (Join-Path $publish 'AscentControl.dll')).VersionInfo.FileVersion -ne $fileVersion){throw 'Desktop file version differs from MSI/backend version'}
 if($PublishOnly){
  Write-Host 'Windows publish verified. Installer authoring skipped.'
  return
 }
 & dotnet tool restore
 if($LASTEXITCODE -ne 0){throw 'Pinned WiX tool restore failed'}
 $msiBase=if($Edition -eq 'acplus'){'AscentControlPlus'}else{'AscentControl'}
 $msi=Join-Path $WorkDir ($msiBase+'-'+$version+'-x64.msi')
 & dotnet tool run wix build (Join-Path $source 'installer\AscentControl.wxs') -arch x64 -d "PublishDir=$publish" -d "ProductVersion=$version" -o $msi
 if($LASTEXITCODE -ne 0){throw 'Public MSI authoring failed'}
}finally{Pop-Location}

# Administrative extraction validates contents without installing the application.
$extract=Join-Path $WorkDir 'extracted'
$log=Join-Path $WorkDir 'administrative-extraction.log'
# Windows Installer serializes administrative extraction across edition builds.
for($attempt=0;$attempt -lt 12;$attempt++){
 $process=Start-Process -FilePath 'msiexec.exe' -ArgumentList @('/a',('"'+$msi+'"'),'/qn',('TARGETDIR="'+$extract+'"'),'/L*v',('"'+$log+'"')) -Wait -PassThru
 if($process.ExitCode -ne 1618){break}
 Start-Sleep -Seconds 5
}
if($process.ExitCode -ne 0){throw 'Public MSI administrative extraction failed'}
$executables=@(Get-ChildItem -LiteralPath $extract -Recurse -File -Filter 'AscentControl.exe')
if($executables.Count -ne 1){throw 'Expected exactly one extracted desktop executable'}
$payload=$executables[0].DirectoryName;$count=0
Test-OwnshipPayload $payload
foreach($file in Get-ChildItem -LiteralPath $publish -Recurse -File){
 $relative=$file.FullName.Substring($publish.Length+1);$other=Join-Path $payload $relative
 if(-not(Test-Path -LiteralPath $other) -or (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $other -Algorithm SHA256).Hash){throw ('Extracted payload mismatch: '+$relative)}
 $count++
}
& (Join-Path $payload 'pyembed\python.exe') -I (Join-Path $source 'tools\verify_public_build.py') --root $payload --reference $source --phase publish @panelVerify
if($LASTEXITCODE -ne 0){throw 'Extracted public payload verification failed'}
New-Item -ItemType Directory -Force -Path $OutputDir|Out-Null
$final=Join-Path $OutputDir (Split-Path -Leaf $msi)
if(Test-Path -LiteralPath $final){throw 'Preserve the existing MSI; select another output directory'}
Copy-Item -LiteralPath $msi -Destination $final
$record=[ordered]@{edition=$Edition;source_commit=$sourceCommit;version=$version;file_version=$fileVersion;msi=$final;bytes=(Get-Item -LiteralPath $final).Length;sha256=(Get-FileHash -LiteralPath $final -Algorithm SHA256).Hash.ToLowerInvariant();verified_payload_files=$count;extracted_payload=$payload;work=$WorkDir;installed=$false;hardware_executed=$false;signed=$false}
if($C01TestImage){$record.c01_test_sha256=$panelPin}
if($OwnshipArchive){$record.ownship_sha256=$ownshipPin}
$record|ConvertTo-Json|Set-Content -Encoding UTF8 (Join-Path $OutputDir ('public-msi-build-result-'+$Edition+'.json'))
Write-Host ($record|ConvertTo-Json -Compress)
