// Ghidra headless script - decompile key libaccs functions (Java version)
// Usage:
//   analyzeHeadless.bat <projectDir> qianniu_re ^
//       -import "D:\软件安装\千牛\9.96.00N\libaccs.dll" ^
//       -scriptPath "c:\Users\li\Desktop\curosr\qianiu\tools" ^
//       -postScript decompile_libaccs.java ^
//       -overwrite

import java.io.File;
import java.io.FileWriter;
import java.io.IOException;

import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.listing.Program;

public class decompile_libaccs extends GhidraScript {

    private static final Object[][] TARGETS = new Object[][] {
        {"registerPushCb", Integer.valueOf(0x2750)},
        {"registerConnectCb", Integer.valueOf(0x2af0)},
        {"bindApp", Integer.valueOf(0x2b40)},
        {"bindUser", Integer.valueOf(0x2e40)},
        {"init", Integer.valueOf(0x1cc0)},
        {"getClient", Integer.valueOf(0x2620)},
        {"sendRequest", Integer.valueOf(0x38a0)},
        {"internal_4640", Integer.valueOf(0x4640)},
        {"internal_4b60", Integer.valueOf(0x4b60)},
        {"internal_2ada0", Integer.valueOf(0x2ada0)},
        {"internal_50d0", Integer.valueOf(0x50d0)},
    };

    private static final String OUTPUT_PATH =
        "c:\\Users\\li\\Desktop\\curosr\\qianiu\\tools\\out\\libaccs_decomp.txt";

    private void writeSection(FileWriter fw, String title) throws IOException {
        fw.write("\n==============================================================================\n");
        fw.write(title + "\n");
        fw.write("==============================================================================\n\n");
    }

    private boolean decompileOne(
        Program program,
        DecompInterface decompiler,
        Address addr,
        String name,
        int rva,
        FileWriter fw
    ) throws Exception {
        writeSection(fw, "FUNCTION " + name + " @ libaccs+0x" + Integer.toHexString(rva) + " (" + addr + ")");
        FunctionManager fm = program.getFunctionManager();
        Function func = fm.getFunctionAt(addr);
        if (func == null) {
            fw.write("[*] no existing function at addr, CreateFunctionCmd...\n");
            CreateFunctionCmd cmd = new CreateFunctionCmd(addr);
            cmd.applyTo(program);
            func = fm.getFunctionAt(addr);
        }
        if (func == null) {
            fw.write("[!] still no function after CreateFunctionCmd\n");
            return false;
        }

        fw.write("name:      " + func.getName() + "\n");
        try {
            fw.write("signature: " + func.getSignature() + "\n");
        } catch (Exception ignored) {}
        fw.write("\n");

        DecompileResults results = decompiler.decompileFunction(func, 60, monitor);
        if (results == null) {
            fw.write("[!] decompiler returned null\n");
            return false;
        }
        if (!results.decompileCompleted()) {
            fw.write("[!] decompile not completed: " + results.getErrorMessage() + "\n");
            return false;
        }
        fw.write(results.getDecompiledFunction().getC());
        fw.write("\n");
        return true;
    }

    @Override
    protected void run() throws Exception {
        Program program = currentProgram;
        Address base = program.getImageBase();
        println("=== libaccs decomp (java script) ===");
        println("program: " + program.getName());
        println("base:    " + base);
        println("output:  " + OUTPUT_PATH);

        File out = new File(OUTPUT_PATH);
        File parent = out.getParentFile();
        if (parent != null && !parent.exists()) {
            parent.mkdirs();
        }

        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(program);

        int ok = 0;
        try (FileWriter fw = new FileWriter(out, false)) {
            fw.write("=== libaccs.dll decompiled (Ghidra Java script) ===\n");
            fw.write("program: " + program.getName() + "\n");
            fw.write("base:    " + base + "\n");
            fw.write("targets: " + TARGETS.length + "\n\n");

            for (Object[] t : TARGETS) {
                String name = (String) t[0];
                int rva = ((Integer) t[1]).intValue();
                Address addr = base.add(rva);
                try {
                    if (decompileOne(program, decompiler, addr, name, rva, fw)) {
                        ok++;
                    }
                } catch (Exception e) {
                    fw.write("[!] exception for " + name + ": " + e + "\n");
                }
                fw.flush();
            }

            writeSection(fw, "SUMMARY");
            fw.write("decompiled OK: " + ok + " / " + TARGETS.length + "\n");
        } finally {
            decompiler.dispose();
        }

        println("done. ok=" + ok + "/" + TARGETS.length + " output=" + OUTPUT_PATH);
    }
}

