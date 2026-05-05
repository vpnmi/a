// Ghidra headless script (Java) — 反编译 wtnet.dll 关键函数
//
// 用法:
//   <ghidra>\support\analyzeHeadless.bat <projectDir> qianniu_re ^
//       -import "D:\软件安装\千牛\9.96.00N\wtnet.dll" ^
//       -postScript decompile_wtnet.java ^
//       -overwrite
//
// 输出:c:\Users\li\Desktop\curosr\qianiu\tools\out\wtnet_decomp.txt

//@author qianniu_re
//@category Analysis
//@menupath Tools.Decompile.Wtnet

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

public class decompile_wtnet extends GhidraScript {

    // wtnet.dll 关键 RVA(handoff 第 7 节)
    private static final Object[][] TARGETS = {
        {"NAL_init_Tnet",                          0x12f8L},
        {"NAL_session_Create",                     0x1398L},   // ★ 关键 — 注册接收 cb
        {"NAL_session_SendFrame",                  0x1113L},
        {"NAL_session_SendData",                   0x12e9L},
        {"NAL_session_SubmitRequest",              0x1bc7L},
        {"NAL_set_slightssl_get_publicKey_cb",     0x1ccbL},
    };

    private static final String OUTPUT_PATH =
        "c:\\Users\\li\\Desktop\\curosr\\qianiu\\tools\\out\\wtnet_decomp.txt";

    private static final int DECOMPILE_TIMEOUT = 60;

    @Override
    public void run() throws Exception {
        Address base = currentProgram.getImageBase();
        println("=== wtnet decomp ===");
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
            f.println("=== wtnet.dll decompiled (Ghidra) ===");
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
        Function func = fm.getFunctionAt(addr);
        if (func == null) {
            f.println("[*] no existing function — createFunctionCmd...");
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
