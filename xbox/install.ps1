# Signs the test package with a throwaway certificate and installs it. Only for GitHub's build machine: it trusts that certificate.
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = 'Stop'
$cert = New-SelfSignedCertificate -Type Custom -Subject ([xml](Get-Content "$PSScriptRoot\Package.appxmanifest")).Package.Identity.Publisher -KeyUsage DigitalSignature `
    -FriendlyName test -CertStoreLocation Cert:\CurrentUser\My -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3', '2.5.29.19={text}')
Export-Certificate -Cert $cert -FilePath "$env:TEMP\test.cer" | Out-Null
Import-Certificate -FilePath "$env:TEMP\test.cer" -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
Import-Certificate -FilePath "$env:TEMP\test.cer" -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
$unlock = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock'
New-Item $unlock -Force | Out-Null; Set-ItemProperty $unlock AllowAllTrustedApps 1 -Type DWord
$package = (Get-ChildItem $Folder -Recurse -Include *.msixbundle, *.appxbundle | Select-Object -First 1).FullName
$signtool = (Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" | Select-Object -Last 1).FullName
& $signtool sign /fd SHA256 /sha1 $cert.Thumbprint $package | Out-Host
if ($LASTEXITCODE) { throw 'not signed' }
Add-AppxPackage $package -DependencyPath @(Get-ChildItem $Folder -Recurse -Include *.appx, *.msix | Where-Object { $_.FullName -match 'Dependencies\\x64' } | ForEach-Object { $_.FullName })
$app = Get-AppxPackage *RaceEngineerRadio* | Select-Object -First 1
"FAMILY=$($app.PackageFamilyName)" | Out-File $env:GITHUB_ENV -Append -Encoding utf8
"PACKAGE=$package" | Out-File $env:GITHUB_ENV -Append -Encoding utf8
"installed $($app.PackageFullName)"
