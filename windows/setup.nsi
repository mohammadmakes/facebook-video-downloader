Unicode true
SetCompressor /SOLID /FINAL lzma
SetCompressorDictSize 64
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define NAME "Facebook and Instagram Downloader"
; the name before Instagram was added. The folder and the exe keep it, so updates, pinned icons and
; "Start with Windows" go on working for people who already have the app
!define OLD "Facebook Video Downloader"
!define EXE "Facebook Video Downloader.exe"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\FacebookVideoDownloader"

Name "${NAME}"
OutFile "${OUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\${OLD}"
InstallDirRegKey HKCU "${KEY}" "InstallLocation"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${NAME}"
VIAddVersionKey "FileDescription" "${NAME} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" ""

!define MUI_ICON "icon.ico"
!define MUI_UNICON "icon.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Open ${NAME}"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!macro CloseApp
  ; ask it to leave by itself first, so its icon beside the clock goes too (0x8032 = wmQuitNow in main.go)
  FindWindow $0 "FacebookVideoDownloaderWindow"
  ${If} $0 <> 0
    SendMessage $0 0x8032 0 0 /TIMEOUT=3000
    Sleep 700
  ${EndIf}
  ; no /T: during an update this setup is itself a child of the app
  nsExec::Exec 'taskkill /F /IM "${EXE}"'
  Pop $0
  ; the downloader ends together with the app; wait until its files are free
  StrCpy $1 0
  ${Do}
    Sleep 400
    ClearErrors
    Delete "$INSTDIR\python\pythonw.exe"
    IntOp $1 $1 + 1
    ${IfNot} ${FileExists} "$INSTDIR\python\pythonw.exe"
      ${Break}
    ${EndIf}
  ${LoopUntil} $1 > 40
!macroend

Var Relaunch

Function .onInit
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/RELAUNCH" $1
  ${IfNot} ${Errors}
    StrCpy $Relaunch 1
  ${EndIf}
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "${NAME} needs 64-bit Windows 10 or 11."
    Abort
  ${EndIf}
FunctionEnd

Section "${NAME}"
  SectionIn RO
  !insertmacro CloseApp
  ; only our own folders are replaced
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\ffmpeg"
  RMDir /r "$INSTDIR\licenses"
  SetOutPath "$INSTDIR"
  File /r "stage\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  Delete "$SMPROGRAMS\${OLD}.lnk"
  CreateShortcut "$SMPROGRAMS\${NAME}.lnk" "$INSTDIR\${EXE}"
  ${If} ${FileExists} "$DESKTOP\${OLD}.lnk"
    Delete "$DESKTOP\${NAME}.lnk"
    Rename "$DESKTOP\${OLD}.lnk" "$DESKTOP\${NAME}.lnk"
  ${EndIf}
  WriteRegStr HKCU "${KEY}" "DisplayName" "${NAME}"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" "$0"
SectionEnd

Section "Desktop shortcut"
  ${If} $Relaunch != 1 ; an update must not bring back a shortcut the person removed
    CreateShortcut "$DESKTOP\${NAME}.lnk" "$INSTDIR\${EXE}"
  ${EndIf}
SectionEnd

Function .onInstSuccess
  ${If} $Relaunch == 1
    Exec '"$INSTDIR\${EXE}"'
  ${EndIf}
FunctionEnd

Section "Uninstall"
  !insertmacro CloseApp
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\ffmpeg"
  RMDir /r "$INSTDIR\licenses"
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\${NAME}.lnk"
  Delete "$DESKTOP\${NAME}.lnk"
  Delete "$SMPROGRAMS\${OLD}.lnk"
  Delete "$DESKTOP\${OLD}.lnk"
  RMDir /r "$LOCALAPPDATA\FacebookVideoDownloader"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "FacebookVideoDownloader"
  DeleteRegKey HKCU "${KEY}"
SectionEnd
