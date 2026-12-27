@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
>install.txt echo AVW_ONLINE_PACKAGE
if exist session.id type session.id >>install.txt
whoami /all >>install.txt 2>&1
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "%~dp0release\install.ps1" >>install.txt 2>&1
set "install_rc=%errorlevel%"
>>install.txt echo install.exit=%install_rc%
>pnp.txt echo AVW_ONLINE_PNP
if exist session.id type session.id >>pnp.txt
pnputil.exe /enum-drivers >>pnp.txt 2>&1
>>pnp.txt echo pnputil.enum.exit=%errorlevel%
for %%s in (mochawifi MochaAud MochaSdio MochaWlan) do sc query %%s >>pnp.txt 2>&1
wmic.exe path Win32_PnPEntity get Name,PNPDeviceID,Service,ConfigManagerErrorCode /format:list >devices.txt 2>&1
>>pnp.txt echo wmic.pnp.exit=%errorlevel%
netsh wlan show interfaces >>pnp.txt 2>&1
>>pnp.txt echo netsh.wlan.exit=%errorlevel%
popd
exit /b %install_rc%
