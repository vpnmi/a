# Qianniu 解密匹配报告 (Round 3)

## A. try_keys_ctypes.py 运行
sqlite3.dll 加载: 失败 + `FileNotFoundError: sqlite3.dll not found: D:\软件安装\千牛\9.91.00N\sqlite3.dll`

### A.1 概况
- 数据库总数: 0
- 成功解密: 0
- keyLen=4 命中: 0
- keyLen=16 命中: 0
- keyLen=32 命中: 0

### A.2 Winner combos(profile + key_format + keyLen)
无(脚本启动即失败,未进入匹配阶段)

### A.3 [OK] 列表
无

### A.4 [FAIL] 列表
无(未进入逐库扫描阶段)

### A.5 完整 stdout 尾部 50 行
```text
[+] using sqlite3.dll: D:\软件安装\千牛\9.91.00N\sqlite3.dll
python : Traceback (most recent call last):
所在位置 C:\Users\li\AppData\Local\Temp\ps-script-993cc2ed-89c3-4410-bebd-ebb271b377c0.ps1:83 字符: 1
+ python try_keys_ctypes.py --verbose 2>&1 | tee run_log.txt
+ ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: (Traceback (most recent call last)::String) [], RemoteException
    + FullyQualifiedErrorId : NativeCommandError
 
  File "C:\Users\li\Desktop\curosr\qianiu\tools\try_keys_ctypes.py", line 480, in <module>
    sys.exit(main() or 0)
             ^^^^^^
  File "C:\Users\li\Desktop\curosr\qianiu\tools\try_keys_ctypes.py", line 385, in main
    sqlite = SQLite(args.sqlite_dll)
             ^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\li\Desktop\curosr\qianiu\tools\try_keys_ctypes.py", line 57, in __init__
    raise FileNotFoundError(f"sqlite3.dll not found: {dll_path}")
FileNotFoundError: sqlite3.dll not found: D:\软件安装\千牛\9.91.00N\sqlite3.dll
```

B. schema dump (步骤 3)
被试 db: 未执行
profile: 未知
key_format: 未知

B.1 表清单(类型/名字/行数)
无

B.2 完整 CREATE 语句
```text
未执行(步骤 1 未产生任何 [OK] 结果)
```

C. 错误 / 异常
- `FileNotFoundError: sqlite3.dll not found: D:\软件安装\千牛\9.91.00N\sqlite3.dll`
- 脚本在初始化 SQLite 包装器阶段退出,未进入 db 扫描与 key/profile 匹配

D. 等待下一步
等待 Claude
