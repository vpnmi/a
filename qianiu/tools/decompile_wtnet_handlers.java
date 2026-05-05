// Ghidra headless script — 反编译 wtnet.dll 12 个 LAB 跳到的真 handler 函数
//
// 用法:
//   <ghidra>\support\analyzeHeadless.bat C:\ghidra_proj qianniu_re ^
//       -process wtnet.dll ^
//       -scriptPath c:\Users\li\Desktop\curosr\qianiu\tools ^
//       -postScript decompile_wtnet_handlers.java
//
// 输出:c:\Users\li\Desktop\curosr\qianiu\tools\out\wtnet_handlers_decomp.txt

//@author qianniu_re
//@category Analysis

import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.util.task.ConsoleTaskMonitor;

import java.io.FileWriter;
import java.io.PrintWriter;
import java.io.File;

public class decompile_wtnet_handlers extends GhidraScript {

    // 12 个 LAB 跳到的真函数 RVA(从 thunk decomp 反推)
    // 哪个是 recv handler:寻找代码里有 decrypt / SSL_read / 缓冲处理 + 调用上行 cb 的
    private static final Object[][] TARGETS = {
        {"FUN_1cdd0_LAB1032",  0x1cdd0L},  // 4 args
        {"FUN_1ce70_LAB10eb",  0x1ce70L},  // 4 args
        {"FUN_1cb70_LAB1195",  0x1cb70L},  // 1 arg
        {"FUN_1cec0_LAB1465",  0x1cec0L},  // 4 args incl ulonglong param_3
        {"FUN_1ccc0_LAB185c",  0x1ccc0L},  // 1 arg
        {"FUN_1cd10_LAB18ca",  0x1cd10L},  // 1 arg
        {"FUN_1ca00_LAB1aeb",  0x1ca00L},  // ★ 5 args(出现 4 次)
        {"FUN_1c4f0_LAB1aff",  0x1c4f0L},  // 4 args(出现 2 次)
        {"FUN_1caf0_LAB1c3f",  0x1caf0L},  // 4 args
        {"FUN_1c330_LAB1c5d",  0x1c330L},  // 4 args
        {"FUN_1c0a0_LAB1ad2",  0x1c0a0L},  // 4 args
        {"FUN_1c3b0_LAB1dfc",  0x1c3b0L},  // ★★ int(uint,void*,uint*,void*) — 最像 recv!
    };

    private static final String OUTPUT_PATH =
        "c:\\Users\\li\\Desktop\\curosr\\qianiu\\tools\\out\\wtnet_handlers_decomp.txt";

    private static final int DECOMPILE_TIMEOUT = 90;

    @Override
    public void run() throws Exception {
        Address base = currentProgram.getImageBase();
        println("=== wtnet handlers decomp ===");
        println("base:    " + base);
        println("output:  " + OUTPUT_PATH);

        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        ConsoleTaskMonitor monitor = new ConsoleTaskMonitor();

        File outDir = new File(OUTPUT_PATH).getParentFile();
        if (outDir != null && !outDir.exists()) outDir.mkdirs();

        PrintWriter f = new PrintWriter(new FileWriter(OUTPUT_PATH));
        try {
            f.println("=== wtnet.dll dispatch table real handlers ===");
            f.println("base:    " + base);
            f.println("targets: " + TARGETS.length);
            f.println();

            int ok = 0;
            for (Object[] t : TARGETS) {
                String name = (String) t[0];
                long rva = (Long) t[1];
                Address addr = base.add(rva);
                if (decompileOne(decompiler, monitor, addr, name, rva, f)) ok++;
                f.flush();
            }

            f.println();
            f.println("==============================================================================");
            f.println("SUMMARY");
            f.println("==============================================================================");
            f.println("decompiled OK: " + ok + " / " + TARGETS.length);
            println("done. ok=" + ok + "/" + TARGETS.length + "  output=" + OUTPUT_PATH);
        } finally {
            f.close();
            decompiler.dispose();
        }
    }

    private boolean decompileOne(DecompInterface decompiler, ConsoleTaskMonitor monitor,
                                  Address addr, String name, long rva, PrintWriter f) {
        f.println();
        f.println("==============================================================================");
        f.println(String.format("FUNCTION %s @ wtnet+0x%x (%s)", name, rva, addr));
        f.println("==============================================================================");
        f.println();

        FunctionManager fm = currentProgram.getFunctionManager();
        Function func = fm.getFunctionAt(addr);
        if (func == null) {
            f.println("[*] no exact function — try createFunctionCmd...");
            CreateFunctionCmd cmd = new CreateFunctionCmd(addr);
            if (cmd.applyTo(currentProgram, monitor)) {
                func = fm.getFunctionAt(addr);
            }
        }
        if (func == null) {
            // 也可能落在某个 enclosing function 内
            func = fm.getFunctionContaining(addr);
        }
        if (func == null) {
            f.println("[!] no function (createFunction failed and no enclosing fn)");
            return false;
        }

        f.println("name:      " + func.getName());
        try {
            f.println("entry:     " + func.getEntryPoint());
            f.println("signature: " + func.getSignature());
            f.println("body:      " + func.getBody().getNumAddresses() + " addresses");
        } catch (Exception e) {}
        f.println();

        try {
            DecompileResults results = decompiler.decompileFunction(func, DECOMPILE_TIMEOUT, monitor);
            if (results == null || !results.decompileCompleted()) {
                String err = results == null ? "null" : results.getErrorMessage();
                f.println("[!] decompile failed: " + err);
                return false;
            }
            f.println(results.getDecompiledFunction().getC());
            return true;
        } catch (Exception e) {
            f.println("[!] exception: " + e.toString());
            return false;
        }
    }
}
