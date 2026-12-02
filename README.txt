旅行日记（PySide6 桌面应用）

用于记录每日任务进展、回顾历史和规划下一天的桌面日记。项目采用 Python、PySide6 和 SQLCipher，支持加密本地存储、云目录快照同步，以及通过 Ollama 运行的本地 AI。

文件说明
- diary_app.py：应用入口
- image/：界面图标资源目录
- travel_diary.db：从源码启动后自动创建或打开的本地数据库
- requirements.txt：依赖列表
- build_exe.bat：Windows 打包脚本
- build_mac.sh：macOS 打包脚本

图标资源（image 目录）
- 程序会按顺序查找：`app.ico`、`icon.ico`
- 建议提供 `image/app.ico`，可同时用于窗口图标和 EXE 图标
- 打包时脚本会自动把 `image` 目录资源打进可执行文件

主要功能
1. 密码保护
- 首次启动需设置密码
- 后续启动需登录
- 日记数据库使用 SQLCipher 加密

2. 每日任务记录
- 每个任务拆分为“进展”和“思考/备注”两个输入框
- 输入内容自动保存（防抖 + 失焦立即保存）
- “进展”支持插入附件（如 MP3、图片等文件）
- 图片在附件区直接预览，音频在附件区可直接播放
- 历史回顾中也会显示“进展附件”（仅查看和播放，不提供删除）

3. 任务管理
- 添加任务
- 重命名任务
- 删除任务
- 上移/下移调整顺序

4. 跨天切换
- 自动检测日期变化
- 新一天自动切换日期
- 历史数据按日期保留

5. 历史记录查看
- 按日期浏览过往任务内容
- 历史中可查看图片和播放音频附件

6. 云存档
- 可将数据库快照保存到同步目录，在另一台设备上恢复

7. 背景自定义
- 支持更换或清除背景图片

本地 AI（可选）
- 总结今日、旅程回顾和生成明日计划通过本机 Ollama 运行。普通日记功能可以直接使用。
- 日记软件和打包 EXE 连接已运行的 Ollama。Ollama 和模型由用户单独安装。
1. 到 https://ollama.com/download 下载适合系统的 Ollama，安装后打开。
2. 在终端下载默认模型（约 23 GB），或使用 Ollama 中已安装的本地文本模型。
   ollama pull qwen3.6:latest
3. 在日记软件中打开「应用设置 → 本地 AI」，点「检测连接」。选择已安装的模型，再点「确定」。
4. 打开「旅程回忆」使用「总结今日」或「总结旅程」，也可以在「设定明日目标」使用「生成明日计划」。
- 如果 AI 按钮提示不可用，请确认 Ollama 正在运行，并在「本地 AI」里检查所选模型是否可用。

从源码运行（以 Windows PowerShell 为例）
1. 安装 Python 3.10+
2. 在项目根目录创建虚拟环境
   python -m venv .venv
3. 激活虚拟环境（PowerShell）
   .\.venv\Scripts\Activate.ps1
   如果提示脚本执行受限，可先执行（当前终端有效）：
   Set-ExecutionPolicy -Scope Process Bypass
4. 安装依赖
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
5. 启动程序
   python diary_app.py

自动化测试

安装依赖后，在项目目录运行 python -m unittest discover -v。测试覆盖云存档恢复与失败保护、后台图片预览，以及三个 AI 入口的模型检测。

代码导览
- travel_diary/storage.py 负责数据库、加密和快照备份与恢复。
- travel_diary/cloud_sync.py 管理快照版本和定时上传。
- travel_diary/thumbnails.py 在后台解密并解码图片缩略图。
- travel_diary/ai_client.py 和 ai_diary.py 负责本机 Ollama 调用与日记内容整理。

退出虚拟环境
deactivate

打包 EXE
方式一：命令行
1. 先激活 .venv（见上方步骤）
2. 打包
   python -m PyInstaller --noconfirm TravelDiary.spec
3. 输出
   dist/TravelDiary.exe

方式二：双击 build_exe.bat（脚本会自动创建/复用 .venv、安装依赖并打包）

macOS 打包使用 build_mac.sh，SQLCipher 的安装见 requirements.txt。
