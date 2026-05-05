# Ghidra headless script — 反编译 libaccs.dll 关键函数
#
# 用法(headless):
#   <ghidra>\support\analyzeHeadless.bat <projectDir> qianniu_re ^
#       -import "D:\软件安装\千牛\9.96.00N\libaccs.dll" ^
#       -postScript decompile_libaccs.py ^
#       -overwrite
#
# 输出文件:c:\Users\li\Desktop\curosr\qianiu\tools\out\libaccs_decomp.txt
#
# 注意:这是 Ghidra Jython 脚本(Python 2 语法 + Java API),不要用 Python 3 直接跑。
#       Ghidra 内部 Jython 解释,跑 analyzeHeadless 时自动调用。

#@author qianniu_re
#@category Analysis
#@menupath Tools.Decompile.Libaccs

from ghidra.app.decompiler import DecompInterface
from ghidra.util.task import ConsoleTaskMonitor
from ghidra.app.cmd.function import CreateFunctionCmd
import os

# 关键 RVA(libaccs.dll,基于前 35 轮 RE 已知)
TARGETS = [
    ("registerPushCb",       0x2750),  # ★ 主目标 — 入站 cb 注册
    ("registerConnectCb",    0x2af0),
    ("bindApp",              0x2b40),
    ("bindUser",             0x2e40),
    ("init",                 0x1cc0),
    ("getClient",            0x2620),
    ("sendRequest",          0x38a0),  # 作 reference,已知出站 work
    ("internal_4640",        0x4640),  # registerPushCb 内部 callee
    ("internal_4b60",        0x4b60),  # 同上
    ("internal_2ada0",       0x2ada0), # v23 heap candidate target
    ("internal_50d0",        0x50d0),  # v32 callee
]

OUTPUT_PATH = r"c:\Users\li\Desktop\curosr\qianiu\tools\out\libaccs_decomp.txt"
DECOMPILE_TIMEOUT = 60  # seconds

def safe_print(s):
    try:
        println(s)
    except:
        print(s)

def write_section(f, title):
    f.write("\n" + "=" * 78 + "\n")
    f.write(title + "\n")
    f.write("=" * 78 + "\n\n")

def decompile_one(decompiler, program, monitor, addr, name, f):
    write_section(f, "FUNCTION %s @ libaccs+0x%x (%s)" % (name, int(addr.subtract(program.getImageBase())), addr))
    fm = program.getFunctionManager()
    func = fm.getFunctionAt(addr)
    if func is None:
        f.write("[*] no existing function at addr,createFunctionCmd...\n")
        cmd = CreateFunctionCmd(addr)
        if cmd.applyTo(program, monitor):
            func = fm.getFunctionAt(addr)
        else:
            f.write("[!] createFunction failed (may not be a valid fn entry or analysis incomplete)\n")
            return False
    if func is None:
        f.write("[!] still no function after createFunctionCmd\n")
        return False

    f.write("name:      %s\n" % func.getName())
    try:
        f.write("signature: %s\n" % func.getSignature())
    except:
        pass
    try:
        f.write("body:      %d addresses\n" % func.getBody().getNumAddresses())
    except:
        pass
    f.write("\n")

    try:
        results = decompiler.decompileFunction(func, DECOMPILE_TIMEOUT, monitor)
        if results is None:
            f.write("[!] decompiler returned None\n")
            return False
        if not results.decompileCompleted():
            err = results.getErrorMessage() if results.getErrorMessage() else "(no error msg)"
            f.write("[!] decompile not completed: %s\n" % err)
            return False
        c = results.getDecompiledFunction().getC()
        f.write(c)
        f.write("\n")
        return True
    except Exception as e:
        f.write("[!] exception: %s\n" % str(e))
        return False

def main():
    program = currentProgram
    base = program.getImageBase()
    safe_print("=== libaccs decomp ===")
    safe_print("program: " + str(program.getName()))
    safe_print("base:    " + str(base))
    safe_print("output:  " + OUTPUT_PATH)

    decompiler = DecompInterface()
    decompiler.openProgram(program)
    monitor = ConsoleTaskMonitor()

    out_dir = os.path.dirname(OUTPUT_PATH)
    if not os.path.exists(out_dir):
        try:
            os.makedirs(out_dir)
        except OSError:
            pass

    f = open(OUTPUT_PATH, "w")
    try:
        f.write("=== libaccs.dll decompiled (Ghidra) ===\n")
        f.write("program: %s\n" % program.getName())
        f.write("base:    %s\n" % str(base))
        f.write("targets: %d\n" % len(TARGETS))
        f.write("\n")

        ok_count = 0
        for name, rva in TARGETS:
            addr = base.add(rva)
            try:
                if decompile_one(decompiler, program, monitor, addr, name, f):
                    ok_count += 1
                f.flush()
            except Exception as e:
                f.write("[!] outer exception for %s: %s\n" % (name, str(e)))
                f.flush()

        write_section(f, "SUMMARY")
        f.write("decompiled OK: %d / %d\n" % (ok_count, len(TARGETS)))
    finally:
        f.close()
        decompiler.dispose()

    safe_print("done. ok=%d/%d  output=%s" % (ok_count, len(TARGETS), OUTPUT_PATH))

main()
