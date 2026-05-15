# Paper Reader

把论文转成可阅读的 HTML,放在 `data/output/` 下,每篇一个目录(含 `index.html` 与 `figs/` 图片)。

本仓库附带一个轻量 HTTP 服务,用于在浏览器里浏览这些 HTML,并正确加载其中引用的本地图片。

## 目录结构

```
data/output/
  ├── deepseek-v4/
  │   ├── index.html
  │   └── figs/fig1.png ...
  ├── attention-is-all-you-need/index.html
  └── deepseek-ocr.html
```

## 启动

```bash
python3 serve.py                 # 默认 http://127.0.0.1:8765
python3 serve.py -p 9000         # 指定端口
python3 serve.py --host 0.0.0.0  # 监听所有网卡
```

打开 `http://127.0.0.1:8765/` 即可看到论文列表,点击进入对应页面。

## Docker 启动

```bash
docker compose up -d        # 后台启动,访问 http://localhost:8765
docker compose logs -f      # 查看日志
docker compose down         # 停止
```

`data/output/` 以只读方式挂载进容器,新增论文无需重启容器即可访问。

## 说明

- 访问 `/<paper>/` 自动渲染该目录下的 `index.html`
- 相对路径资源(如 `figs/fig1.png`)正常加载
- 仅依赖 Python 标准库,无需安装任何包
- 停止服务: `Ctrl+C`,或后台运行时 `lsof -ti:8765 | xargs kill`
