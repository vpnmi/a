# Qianniu 解密匹配报告 (Round 2)

## A. 步骤 1 - sqlcipher3 安装
命令 1:
`python -m pip install sqlcipher3-binary`

输出尾部:
```text
ERROR: Could not find a version that satisfies the requirement sqlcipher3-binary (from versions: none)
ERROR: No matching distribution found for sqlcipher3-binary
```

命令 2 (备用):
`python -m pip install pysqlcipher3`

输出尾部:
```text
error: Microsoft Visual C++ 14.0 or greater is required. Get it with "Microsoft C++ Build Tools": https://visualstudio.microsoft.com/visual-cpp-build-tools/
ERROR: Failed building wheel for pysqlcipher3
Failed to build pysqlcipher3
ERROR: Could not build wheels for pysqlcipher3, which is required to install pyproject.toml-based projects
```

## B. 步骤 2 - try_keys.py 运行
执行:
`python try_keys.py --verbose`

完整 stdout:
```text
ERROR: pip install sqlcipher3-binary
```

### B.1 解密成功统计
- 数据库总数: 0
- 成功解密: 0 (0%)
- keyLen=16 命中: 0 次
- keyLen=4 命中: 0 次(可能为噪声)
- 赢家 profile 分布:
  - 无

### B.2 失败的 db 列表
无逐库扫描结果。  
推测原因: `try_keys.py` 运行前置依赖未满足(缺 `sqlcipher3-binary` / `pysqlcipher3` 可用环境),脚本启动即退出,未进入 db 扫描阶段。

### B.3 key_matches.json 摘要
未生成 `c:\Users\li\Desktop\curosr\qianiu\.secrets\key_matches.json`。

## C. 步骤 3 - schema dump
被试 db: 未执行  
赢家 profile: 未知  
keyLen: 未知

### C.1 schema 输出(完整 SQL)
```sql
profile 不匹配/依赖未就绪,暂跳过 schema
```

C.2 表的行数
无

D. 异常 / 错误
- `sqlcipher3-binary` 在当前 Python/Windows 环境无可用发行版
- `pysqlcipher3` 需要本机安装 MSVC Build Tools 才能编译
- `try_keys.py` 因缺依赖直接退出: `ERROR: pip install sqlcipher3-binary`

E. 下一步等待
等待 Claude 指示。
