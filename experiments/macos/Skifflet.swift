import Darwin
import Foundation
import Virtualization

// Only a complete ordered transcript followed by a clean guest shutdown succeeds.
struct Report {
    static let expected = [
        "SKIFFLET/1 READY arm64 systemd cgroup2",
        "SKIFFLET/1 PASS exit0 0 streams=2",
        "SKIFFLET/1 PASS exit42 42 streams=2",
        "SKIFFLET/1 PASS term 0 streams=2",
        "SKIFFLET/1 CLEAN 3",
    ]

    static func frames(_ serial: Data) -> [String] {
        guard serial.count <= 256 * 1024, serial.last == 10,
              let text = String(data: serial, encoding: .utf8) else { return [] }
        return text.replacingOccurrences(of: "\r\n", with: "\n")
            .split(separator: "\n").filter { $0.contains("SKIFFLET/") }.map(String.init)
    }

    static func valid(_ serial: Data) -> Bool { frames(serial) == expected }

    static func imageOutput(_ serial: Data) -> String? {
        let rows = frames(serial)
        let prefix = "SKIFFLET/1 OUTPUT "
        guard rows.count == 4, rows[0] == expected[0], rows[1].hasPrefix(prefix),
              rows[2] == "SKIFFLET/1 PASS hello-world 0", rows[3] == "SKIFFLET/1 CLEAN 1",
              let data = Data(base64Encoded: String(rows[1].dropFirst(prefix.count))),
              sha256(data) == Hub.output else { return nil }
        return String(data: data, encoding: .ascii)
    }

    static func test() {
        func check(_ lines: [String]) -> Bool {
            valid(Data((lines.joined(separator: "\r\n") + "\r\n").utf8))
        }
        precondition(check(["Linux boot"] + expected))
        precondition(!check(Array(expected.dropLast())))
        precondition(!check(Array(expected.reversed())))
        precondition(!check(expected + ["SKIFFLET/1 FAIL"]))
        precondition(!check(expected + expected))
        precondition(!check(["SKIFFLET/2 READY"] + expected))
        precondition(!check(["prefix " + expected[0]] + expected.dropFirst()))
        precondition(!valid(Data(expected.joined(separator: "\n").utf8)))
        precondition(!check([String(repeating: "x", count: 262144)] + expected))
    }
}

struct CommandResult {
    let status: Int32
    let stdout: Data
    let stderr: Data

    init?(_ serial: Data, name: String) {
        let rows = Report.frames(serial)
        guard rows.count == 3, rows[0] == Report.expected[0] else { return nil }
        if rows[1] == "SKIFFLET/1 MISSING \(name)" && rows[2] == "SKIFFLET/1 CLEAN 0" {
            status = 127
            stdout = Data()
            stderr = Data("skifflet: command not found in \(name)\n".utf8)
            return
        }
        let fields = rows[1].components(separatedBy: " ")
        guard rows[2] == "SKIFFLET/1 CLEAN 1", fields.count == 7,
              Array(fields.prefix(3)) == ["SKIFFLET/1", "COMMAND", name],
              let code = Int32(fields[4]), (0...255).contains(code),
              let out = Self.decode(fields[5]), let err = Self.decode(fields[6]) else { return nil }
        var diagnostic = ""
        switch fields[3] {
        case "exit": break
        case "signal" where code > 128: diagnostic = "killed by signal \(code - 128)"
        case "timeout" where code == 124: diagnostic = "command exceeded 6 seconds"
        case "overflow" where code == 125: diagnostic = "command output exceeded 32 KiB per stream"
        default: return nil
        }
        stdout = out
        stderr = err + (diagnostic.isEmpty ? Data() : Data("skifflet: \(diagnostic)\n".utf8))
        status = code
    }

    private static func decode(_ field: String) -> Data? {
        if field == "-" { return Data() }
        guard !field.isEmpty, let data = Data(base64Encoded: field), data.count <= 32768,
              data.base64EncodedString() == field else { return nil }
        return data
    }

    static func test() {
        func parse(_ row: String, clean: String = "1") -> CommandResult? {
            let serial = "\(Report.expected[0])\nSKIFFLET/1 \(row)\nSKIFFLET/1 CLEAN \(clean)\n"
            return CommandResult(Data(serial.utf8), name: "alpine")
        }
        let valid = "COMMAND alpine exit 42 Zg== -"
        precondition(parse(valid)?.stdout == Data([102]))
        precondition(parse(valid)?.status == 42)
        precondition(parse(valid, clean: "0") == nil)
        precondition(parse("MISSING alpine", clean: "0")?.status == 127)
        precondition(parse("MISSING alpine") == nil)
        precondition(parse(valid + "\nSKIFFLET/1 FAIL") == nil)
        precondition(parse("COMMAND busybox exit 42 Zg== -") == nil)
        precondition(parse("COMMAND alpine exit 256 - -") == nil)
        precondition(parse("COMMAND alpine timeout 0 - -") == nil)
        precondition(parse("COMMAND alpine exit 0 !! -") == nil)
        precondition(parse("COMMAND alpine exit 0 - " + Data(count: 32769).base64EncodedString()) == nil)
        precondition(terminalText(Data([27, 91, 65, 13, 9, 10])) == "\\u{001b}[A\\u{000d}\t\n")
    }

    // Preserve bytes for pipes. Never send guest escape sequences to a terminal.
    static func write(_ bytes: Data, to stream: FileHandle) {
        if isatty(stream.fileDescriptor) == 0 {
            stream.write(bytes)
            return
        }
        stream.write(Data(terminalText(bytes).utf8))
    }

    private static func terminalText(_ bytes: Data) -> String {
        var text = ""
        for scalar in String(decoding: bytes, as: UTF8.self).unicodeScalars {
            if scalar != "\n" && scalar != "\t" && CharacterSet.controlCharacters.contains(scalar) {
                text += String(format: "\\u{%04x}", scalar.value)
            } else {
                text.unicodeScalars.append(scalar)
            }
        }
        return text
    }
}

struct Problem: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}

func fail(_ message: String) -> Never {
    restoreTerminal()
    FileHandle.standardError.write(Data("skifflet: \(message)\n".utf8))
    exit(1)
}

func checkedInput(_ name: String, _ digest: String) throws -> URL {
    guard let binary = Bundle.main.executableURL else { throw Problem("cannot find executable") }
    let url = binary.resolvingSymlinksInPath().deletingLastPathComponent().appendingPathComponent(name)
    let attributes = try FileManager.default.attributesOfItem(atPath: url.path)
    guard attributes[.type] as? FileAttributeType == .typeRegular,
          let bytes = attributes[.size] as? Int, bytes <= 128 * 1024 * 1024 else {
        throw Problem("invalid input \(name)")
    }
    let data = try Data(contentsOf: url, options: .mappedIfSafe)
    let actual = sha256(data)
    guard actual == digest else { throw Problem("digest mismatch for \(name)") }
    return url
}

final class Session: NSObject, VZVirtualMachineDelegate {
    let vm: VZVirtualMachine
    let imageDisk: URL?
    let commandImage: String?
    let terminal: ShellTerminal?
    let gateway: AlpineGateway?
    let pipe = Pipe()
    private var serial = Data()
    private var cancelled = false
    private var events: [DispatchSourceProtocol] = []

    init(loader: VZLinuxBootLoader, imageDisk: URL?, commandImage: String?,
         terminal: ShellTerminal?, packages: Bool) throws {
        self.imageDisk = imageDisk
        self.commandImage = commandImage
        self.terminal = terminal
        gateway = packages ? AlpineGateway() : nil
        let config = VZVirtualMachineConfiguration()
        config.bootLoader = loader
        config.cpuCount = 2
        config.memorySize = 1024 * 1024 * 1024
        config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
        let console = VZVirtioConsoleDeviceSerialPortConfiguration()
        console.attachment = VZFileHandleSerialPortAttachment(
            fileHandleForReading: terminal?.input.fileHandleForReading, fileHandleForWriting: pipe.fileHandleForWriting)
        config.serialPorts = [console]
        if packages { config.socketDevices = [VZVirtioSocketDeviceConfiguration()] }
        try config.validate()
        guard config.networkDevices.isEmpty, config.storageDevices.isEmpty,
              config.directorySharingDevices.isEmpty, config.socketDevices.count == (packages ? 1 : 0) else {
            throw Problem("unexpected host connection")
        }
        vm = VZVirtualMachine(configuration: config)
        super.init()
        vm.delegate = self
        try gateway?.install(on: vm)
        terminal?.abort = { [weak self] in self?.cancel() }
    }

    private func drain() {
        let fd = pipe.fileHandleForReading.fileDescriptor
        var buffer = [UInt8](repeating: 0, count: 8192)
        while true {
            let bytes = read(fd, &buffer, buffer.count)
            if bytes <= 0 { return }
            if let terminal {
                do { try terminal.consume(buffer.prefix(bytes)) }
                catch {
                    terminal.close()
                    FileHandle.standardError.write(Data("skifflet: \(error)\n".utf8))
                    cancel()
                    return
                }
                continue
            }
            guard serial.count + bytes <= 256 * 1024 else { cancel(); return }
            serial.append(contentsOf: buffer.prefix(bytes))
        }
    }

    func run() -> Never {
        let fd = pipe.fileHandleForReading.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { fail("serial setup failed") }
        let reader = DispatchSource.makeReadSource(fileDescriptor: fd, queue: .main)
        reader.setEventHandler { self.drain() }
        reader.resume()
        events.append(reader)
        for sig in [SIGTERM, SIGINT, SIGHUP, SIGQUIT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { self.cancel() }
            source.resume()
            events.append(source)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 75) {
            if self.terminal?.awaitingAttach ?? true { self.cancel() }
        }
        if terminal != nil {
            DispatchQueue.main.asyncAfter(deadline: .now() + 675) { self.cancel() }
        }
        vm.start { result in
            if let disk = self.imageDisk { try? FileManager.default.removeItem(at: disk) }
            if case .failure(let error) = result { fail("boot failed. \(error.localizedDescription)") }
        }
        dispatchMain()
    }

    func cancel() {
        guard !cancelled else { return }
        cancelled = true
        gateway?.stop()
        terminal?.close()
        guard vm.canStop else { fail("session interrupted") }
        vm.stop { _ in fail("session interrupted, guest stopped") }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { fail("shutdown deadline") }
    }

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        gateway?.stop()
        drain()
        if serial.range(of: Data("SKIFFLET/1 FAIL".utf8)) != nil {
            fail("guest rejected the trial")
        }
        guard !cancelled else { fail("session interrupted") }
        if let terminal { terminal.finish() }
        if let name = commandImage {
            guard let result = CommandResult(serial, name: name) else { fail("incomplete command result") }
            CommandResult.write(result.stdout, to: .standardOutput)
            CommandResult.write(result.stderr, to: .standardError)
            exit(result.status)
        }
        if imageDisk != nil {
            guard let output = Report.imageOutput(serial) else { fail("image evidence incomplete") }
            print("\n--- hello-world output ---\n\(output)\n--- end of image output ---")
            print("Skifflet · /hello exited 0 · cleanup verified · guest powered off")
            exit(0)
        }
        guard Report.valid(serial) else { fail("guest stopped without complete evidence") }
        print("PASS  One Linux ARM64 boot with systemd and cgroup v2")
        print("PASS  OCI jobs exited with 0 and 42")
        print("PASS  Service handled SIGTERM and exited with 0")
        print("PASS  Both streams verified for all three invocations")
        print("PASS  Cleanup verified and guest powered off")
        exit(0)
    }

    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        gateway?.stop()
        fail("guest error. \(error.localizedDescription)")
    }
}

@main
struct CLI {
    static func main() {
        var args = Array(CommandLine.arguments.dropFirst())
        let packages = args == ["run", "--network=alpine", "-it", "alpine", "sh"]
        if packages { args.remove(at: 1) }
        let interactive = args == ["run", "-it", "alpine", "sh"]
        if interactive {
            args.remove(at: 1)
        } else if args.first == "run", args.dropFirst().first?.hasPrefix("-") == true {
            fail("supported interactive command: skifflet run [--network=alpine] -it alpine sh")
        }
        if args == ["self-test"] {
            Report.test()
            CommandResult.test()
            ShellTerminal.test()
            AlpineGateway.test()
            print("PASS  Serial report checks")
            return
        }
        if args == ["--help"] || args.isEmpty {
            print("Usage: skifflet doctor | smoke | self-test | run hello-world")
            print("       skifflet run (alpine|busybox) COMMAND [ARG ...]")
            print("       skifflet run [--network=alpine] -it alpine sh")
            return
        }
        let isImage = args.first == "run" && args.count >= 2
        guard args == ["doctor"] || args == ["smoke"] || isImage else { fail("unsupported command") }
        guard getuid() != 0, geteuid() != 0 else { fail("run as an unprivileged user") }
        umask(0o077)
        guard VZVirtualMachine.isSupported else { fail("virtualization unavailable") }
        var disk: URL?
        do {
            if interactive { try ShellTerminal.requireTTY() }
            let kernel = try checkedInput("Image", kernelSHA)
            let loader = VZLinuxBootLoader(kernelURL: kernel)
            let base = try checkedInput("guest.cpio.gz", ramdiskSHA)
            let image = isImage ? try Hub.selected(args[1]) : nil
            if let image { disk = try image.ramdisk(base, arguments: Array(args.dropFirst(2))) }
            loader.initialRamdiskURL = disk ?? base
            let unit = interactive ? "shell.service skifflet.tty=1" : "session.service"
            loader.commandLine = "console=hvc0 quiet panic=-1 skifflet.guest=arm64 " +
                "systemd.unit=\(unit) systemd.show_status=false systemd.log_level=warning"
            if let image { loader.commandLine += " skifflet.image=\(image.name)" }
            if packages { loader.commandLine += " skifflet.network=alpine" }
            let command = image?.runsCommand == true ? image?.name : nil
            let session = try Session(loader: loader, imageDisk: disk, commandImage: command,
                                      terminal: interactive ? ShellTerminal() : nil, packages: packages)
            if packages {
                let intro = "Alpine package mode · disposable root · restricted HTTPS gateway\n" +
                    "Run apk add curl, then curl -fsS http://127.0.0.1:18080/example\n"
                FileHandle.standardError.write(Data(intro.utf8))
            }
            if command != nil { session.run() }
            print("Linux ARM64  ·  2 vCPUs  ·  1 GiB  ·  memory-backed root")
            print("Verified kernel and ramdisk  ·  no network, disks, shares or host sockets")
            if args == ["smoke"] || isImage {
                if isImage { print("Running /hello with Skifflet, Youki and systemd") }
                fflush(stdout)
                session.run()
            }
        } catch {
            if let disk { try? FileManager.default.removeItem(at: disk) }
            fail(String(describing: error))
        }
    }
}
