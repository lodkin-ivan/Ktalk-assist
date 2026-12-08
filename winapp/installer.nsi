; Установщик Meetings Digest для Windows. Собирается winapp/package.sh (makensis), передаются VERSION, STAGE, OUTFILE.
; Ставится для текущего пользователя, права администратора не нужны.
Unicode true
SetCompressor /SOLID lzma
!include "MUI2.nsh"

!define APP "Meetings Digest"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MeetingsDigest"
!define RUN_KEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define TRAY_CLASS "MeetingsDigestTray"
!define PYW "$INSTDIR\python\pythonw.exe"
!define ARGS '-X utf8 "$INSTDIR\app\winapp.py"'

Name "${APP}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
InstallDirRegKey HKCU "${UNINST_KEY}" "InstallLocation"
RequestExecutionLevel user
BrandingText "${APP} ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1049 "ProductName" "${APP}"
VIAddVersionKey /LANG=1049 "FileDescription" "Установщик ${APP}"
VIAddVersionKey /LANG=1049 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=1049 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1049 "LegalCopyright" "${APP}"

!define MUI_ICON "${STAGE}/app/icon.ico"
!define MUI_UNICON "${STAGE}/app/icon.ico"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Запустить ${APP}"
!define MUI_FINISHPAGE_RUN_FUNCTION RunApp
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

!macro CloseApp
  FindWindow $0 "${TRAY_CLASS}" ""
  IntCmp $0 0 +3
    SendMessage $0 ${WM_CLOSE} 0 0
    Sleep 2000
!macroend

Function RunApp
  Exec '"${PYW}" ${ARGS}'
FunctionEnd

Section "Install"
  !insertmacro CloseApp
  ; старую версию кода убираем целиком, данные пользователя лежат отдельно (%APPDATA%\Meetings Digest)
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  SetOutPath "$INSTDIR"
  File /r "${STAGE}/python"
  File /r "${STAGE}/app"
  File "/oname=Как установить.txt" "${STAGE}/INSTALL.txt"
  WriteUninstaller "$INSTDIR\uninstall.exe"

  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "${PYW}" '${ARGS}' "$INSTDIR\app\icon.ico" 0
  CreateShortcut "$DESKTOP\${APP}.lnk" "${PYW}" '${ARGS}' "$INSTDIR\app\icon.ico" 0

  ; если был включён автозапуск — обновить путь к Python
  ReadRegStr $1 HKCU "${RUN_KEY}" "${APP}"
  StrCmp $1 "" +2
    WriteRegStr HKCU "${RUN_KEY}" "${APP}" '"${PYW}" ${ARGS} --background'

  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${APP}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\app\icon.ico"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  !insertmacro CloseApp
  DeleteRegValue HKCU "${RUN_KEY}" "${APP}"
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  Delete "$INSTDIR\Как установить.txt"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  MessageBox MB_YESNO "Удалить также настройки, ключи API и результаты?$\n$APPDATA\${APP}" /SD IDNO IDNO +2
    RMDir /r "$APPDATA\${APP}"
SectionEnd
