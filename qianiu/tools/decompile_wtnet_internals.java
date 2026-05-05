// Ghidra headless script — 反编译 wtnet.dll 内部 easy_io dispatch table 的 LAB 函数
//
// 用法:
//   <ghidra>\support\analyzeHeadless.bat C:\ghidra_proj qianniu_re ^
//       -process wtnet.dll ^
//       -scriptPath c:\Users\li\Desktop\curosr\qianiu\tools ^
//       -postScript decompile_wtnet_internals.java
//   (用 -process 复用已 import 的 wtnet,不再 -import)
//
// 输出:c:\Users\li\Desktop\curosr\qianiu\tools\out\wtnet_internals_decomp.txt

//@author qianniu_re
//@category Analysis
//@menupath Tools.Decompile.WtnetInternals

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

public class decompile_wtnet_internals extends GhidraScript {

    // 来自 NAL_init_Tnet 反编译:存到全局 dispatch table 的 LAB 地址 + 关键 thunk
    private static final Object[][] TARGETS = {
        // LAB_*(easy_io 事件 handlers)
        {"LAB_1032",            0x1032L},   // _DAT_180065c00 / 180065ae0
        {"LAB_10eb",            0x10ebL},   // _DAT_180065bc0 / 180065aa0
        {"LAB_1195",            0x1195L},   // _DAT_180065c10 / 180065af0
        {"LAB_1465",            0x1465L},   // _DAT_180065c20 / 180065b00
        {"LAB_185c",            0x185cL},   // _DAT_180065c08 / 180065ae8
        {"LAB_18ca",            0x18caL},   // _DAT_180065c18 / 180065af8
        {"LAB_1aeb",            0x1aebL},   // _DAT_180065bc8 / 180065aa8 / 180065b38 ★ 出现 4 次
        {"LAB_1aff",            0x1affL},   // _DAT_180065bb8 / 180065a98 ★ 出现 2 次
        {"LAB_1c3f",            0x1c3fL},   // _DAT_180065c28 / 180065b08
        {"LAB_1c5d",            0x1c5dL},   // DAT_180066158
        {"LAB_1ad2",            0x1ad2L},   // _DAT_180061c58(NAL_init 末尾)
        {"LAB_1dfc",            0x1dfcL},   // *(longlong*)(DAT_1800618e0 + 8) = LAB_180001dfc
        // 关键 thunk(wtnet 内部函数,跟到真实位)
        {"thunk_easy_io_create_7eb0",  0x7eb0L},   // 创建 io
        {"thunk_register_cb_9a40",     0x9a40L},   // 注册 cb 到 io(传 LAB_180001aeb 进去)
        {"thunk_easy_io_start_8340",   0x8340L},   // 启动 io loop
        {"thunk_alloc_session_3950",   0x3950L},   // session 分配器
        {"thunk_alloc_keys_f740",      0xf740L},   // 60 字节 sub-struct 分配
        {"thunk_connect_38d0",         0x38d0L},   // 连接发起
    };

    private static final String OUTPUT_PATH =
        "c:\\Users\\li\\Desktop\\curosr\\qianiu\\tools\\out\\wtnet_internals_decomp.txt";

    private static final int DECOMPILE_TIMEOUT = 60;

    @Override
    public void run() throws Exception {
        Address base = currentProgram.getImageBase();
        println("=== wtnet internals decomp ===");
        println("program: " + currentProgram.getName());
        println("base:    " + base);
        println("output:  " + OUTPUT_PATH);

        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        ConsoleTaskMonitor monitor = new ConsoleTaskMonitor();

        File outDir = new File(OUTPUT_PATH).getParentFile();
        if (outDir != null && !outDir.exists()) outDir.mkdirs();

        PrintWriter f = new PrintWriter(new FileWriter(OUTPUT_PATH));
        try {
            f.println("=== wtnet.dll internals decompiled (Ghidra) ===");
            f.println("program: " + currentProgram.getName());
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
        Function func = fm.getFunctionContaining(addr);
        if (func == null) {
            f.println("[*] no enclosing function — try createFunctionCmd at exact addr...");
            CreateFunctionCmd cmd = new CreateFunctionCmd(addr);
            if (cmd.applyTo(currentProgram, monitor)) {
                func = fm.getFunctionAt(addr);
            } else {
                f.println("[!] createFunction failed");
                return false;
            }
        }
        if (func == null) {
            f.println("[!] still no function");
            return false;
        }

        f.println("name:      " + func.getName());
        try {
            f.println("entry:     " + func.getEntryPoint());
            f.println("signature: " + func.getSignature());
        } catch (Exception e) {}
        try {
            f.println("body:      " + func.getBody().getNumAddresses() + " addresses");
        } catch (Exception e) {}
        f.println();

        try {
            DecompileResults results = decompiler.decompileFunction(func, DECOMPILE_TIMEOUT, monitor);
            if (results == null) {
                f.println("[!] decompiler returned null");
                return false;
            }
            if (!results.decompileCompleted()) {
                String err = results.getErrorMessage();
                f.println("[!] decompile not completed: " + (err == null ? "(no msg)" : err));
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
