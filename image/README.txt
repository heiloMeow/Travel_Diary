将应用图标文件放在此目录。

推荐文件名（按优先级查找）：
1. app.ico
2. icon.ico
3. app.png
4. icon.png
5. logo.png
6. app.svg
7. icon.svg
8. logo.svg

说明：
- 程序默认附带了 app.svg，可直接使用。
- 任务卡片重命名按钮会优先使用 edit.svg（可自行替换）。
- 运行时窗口图标会从 image 目录读取上述文件。
- 打包脚本会自动把 image 目录资源打进 exe。
- Windows 任务栏/可执行文件图标建议提供 app.ico。
