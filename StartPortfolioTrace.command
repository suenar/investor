#!/bin/zsh
set -e
cd "$(dirname "$0")"
python=.venv/bin/python
if [[ ! -x "$python" ]]; then
  print '尚未安装项目环境，请先按 README.md 完成安装。'
  read '?按回车关闭'
  exit 1
fi
if "$python" -c 'import socket; s=socket.socket(); s.settimeout(1); raise SystemExit(s.connect_ex(("127.0.0.1",8765)))' 2>/dev/null; then
  print 'PortfolioTrace 的 8765 端口已有服务运行。请先在原启动窗口按 Ctrl+C 关闭，再双击本文件。'
  print '这次没有启动第二个服务，避免网页继续连接旧版本。'
  read '?按回车关闭'
  exit 1
fi
print 'PortfolioTrace · 实际自动采集频率和版本可在网页底部查看。'
print '打开 http://127.0.0.1:8765，保持此窗口开启。关闭服务请按 Ctrl+C，已保存的数据不会丢失。'
exec "$python" -B -m autoinvest serve
