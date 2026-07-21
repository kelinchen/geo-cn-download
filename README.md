# GEO Download

> 零依赖 GEO 数据集下载工具，一个 `python` 命令直接跑。
> Pure Python stdlib，跨平台（Windows / Linux / macOS）。

```bash
# 下载一个 GEO 数据集，就一行：
python geo_download.py GSE72872 --dir ./GSE72872_RAW
```

---

## 2 分钟上手

**唯一要求：Python 3.7+**

```bash
# 1. 下载这个仓库（或者就拷 geo_download.py 一个文件）
# 2. 跑它：
python geo_download.py GSE72872 --dir ./my_data

# 脚本会自动：
#   - 探测 GEO 服务器（FTP / HTTPS）
#   - 获取文件清单
#   - 选最优下载策略（优先单个文件逐个下）
#   - 自动下载 aria2c（如果系统没有）
#   - 下载完后验证每个文件完整性
#   - 坏了自动重试，最多 3 轮
```

> 不需要 pip install、不需要安装 aria2c/wget、不需要配环境变量。

---

## 它能下载什么

| 数据类型 | 文件格式 | 典型大小 | 下载方式 |
|----------|----------|---------|----------|
| Illumina 甲基化芯片 | IDAT | ~4 MB × 500 | **GSM 逐个下载（首选）** |
| Affymetrix 芯片 | CEL | ~30 MB × 50 | GSM 逐个下载 |
| 单细胞 (10x Visium) | SF / H5 / MTX | ~1-100 MB | GSM 逐个下载 |
| 单细胞 (10x Genomics) | H5 / MTX / LOOM | ~1-100 MB | GSM 逐个下载 |
| ChIP-seq (ENCODE) | BAM / BigBed / BigWig | ~100 MB-10 GB | GSM 逐个 / Archive 降级 |
| RNA-seq processed | TXT / CSV / TSV | < 100 MB | FTP 逐个 |
| 任何 GEO supplementary 文件 | 任意 | 不定 | 自适应 |

---

## 工作方式

```
Phase 1: 指纹识别
  ├── 探测 FTP 可达性
  ├── 获取 filelist.txt（精确文件大小）
  ├── 探测 GSM-level URL（用真实文件测试）
  ├── 文件类型分析（classify_file: 40+ 格式）
  └── 输出数据集指纹

Phase 2: 策略分发（三路，按优先级）
  ├── Strategy A: GSM-level 逐个下载 ← 首选
  │   └── 每个文件 4 MB，独立 aria2 无限重试，无解压
  ├── Strategy B: Archive (RAW.tar) 下载 ← 降级
  │   └── 下载 → 解压 → 验证每个内部文件
  └── Strategy C: FTP 逐个下载 ← 兜底
      └── 无 Archive 时，按文件大小分 aria2/wget/curl

Phase 3: 五层完整性验证 + 自动重试
  ├── ① 文件非空
  ├── ② 非 NCBI Abuse 页面 (≠ 3874 bytes)
  ├── ③ 大小匹配 filelist.txt ±5%
  ├── ④ gzip CRC32 全量解压校验
  ├── ⑤ Magic Bytes 格式签名（IDAT/CEL/BAM）
  └── 损坏文件自动重试（最多 3 轮）

Phase 4: 报告
  ├── download_report.json（完整记录）
  └── failures.json（失败明细，用于 --resume-failed）
```

---

## 所有命令

```bash
# 基本下载
python geo_download.py GSE72872                     # 自动检测类型 + 下载
python geo_download.py GSE72872 --dir ./data        # 指定输出目录
python geo_download.py GSE72872 --type methylation  # 手动指定类型

# 验证 & 恢复
python geo_download.py GSE72872 --verify-only       # 仅校验已有文件
python geo_download.py GSE72872 --resume-failed     # 重试上次失败的文件

# 类型选项（影响策略选择）
python geo_download.py GSE72872 --type methylation      # 甲基化芯片
python geo_download.py GSE72872 --type affymetrix       # Affymetrix 芯片
python geo_download.py GSE72872 --type rnaseq_raw       # RNA-seq 原始数据
python geo_download.py GSE72872 --type rnaseq_processed # RNA-seq 处理数据
python geo_download.py GSE72872 --type single_cell      # 单细胞

# 中文路径兼容
python geo_download.py GSE72872 --dir ./temp --move-to "D:\项目\GEO数据"
```

---

## 跨平台支持

| 平台 | Python | aria2c | wget | curl |
|------|--------|--------|------|------|
| Windows | ✅ | 自动从 GitHub 下载 | 自动下载 | 内置 |
| Linux | ✅ | 自动从 GitHub 下载 | `apt install wget` | 内置 |
| macOS | ✅ | `brew install aria2` | `brew install wget` | 内置 |

> 如果 aria2c 和 wget 都不可用，自动降级到 curl（全平台内置）。

---

## 关键发现：GSM 级别 URL

```
之前:
  GSE 级别: /geo/download/?acc=GSE72872&file=GSMxxx.idat.gz
  → HTTP 404（文件在 tar 内部，GSE 端点无法访问）

现在:
  GSM 级别: /geo/download/?acc=GSM1873683&file=GSM1873683_xxx.idat.gz
  → HTTP 200 + 返回真实 IDAT 数据（4.3 MB）
  
  效果: 不下载 2 GB 的 RAW.tar，每个 4 MB 文件独立下载
  坏了只损失 4 MB，不损失 2 GB
```

---

## 文件结构

```
geo-download/
├── geo_download.py     # 主下载脚本（单文件，就这一个也够用）
├── geo_verify.py       # 独立完整性验证工具
├── SKILL.md            # OpenCode 集成（可选，不影响脚本使用）
├── README.md           # 本文件
└── .gitignore
```

---

## License

MIT
