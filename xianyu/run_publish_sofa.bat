@echo off
chcp 65001 >nul
cd /d "c:\Users\Administrator\Desktop\cursor\xianyukefu\xianyu-auto-reply-main"
set IMG=C:\Users\Administrator\.cursor\projects\c-Users-Administrator-Desktop-cursor-xianyukefu\assets\c__Users_Administrator_AppData_Roaming_Cursor_User_workspaceStorage_0aceb5d128e16a11ac229f1b1d436fc9_images_22211-78e29669-66b3-489d-a47f-2b2929f71f8b.png
python publish_1688item.py --image-file "%IMG%" --title "米白布藝沙發" --desc "現代簡約布藝沙發，含腳凳，舒適實用" --price 999
pause
