# augusos 源码目录

这里是 **Augus OS 27 January V1.0.0** 的源码与构建目录。

- **第一次了解这个系统 / 只想使用** → 看仓库根目录的 [用户 README](../README.md)。
- **要构建、改代码、跑测试、提 PR** → 看 [开发者与贡献者指南](../DEVELOPERS.md)。
- **安装后设置与各应用用法** → 看 [AugusOS 安装后设置教程](../AugusOS_安装后设置教程.txt)。

## 最短构建路径

```bash
cd augusos
sudo bash scripts/host-setup-ubuntu.sh
sudo bash scripts/build-ubuntu.sh
# 产物：out/augusos-V1.0.0-amd64.iso
```

## 测试

```bash
bash tests/remote/run_all.sh
bash tests/breathe/run_all.sh
bash tests/region/run_all.sh
bash tests/autoupdate/run_all.sh
```

版本号固定为 `V1.0.0`；系统名称固定为 `Augus OS 27 January`；项目自有代码采用 GPL-2.0。
