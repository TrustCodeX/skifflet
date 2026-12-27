import CryptoKit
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

    static func valid(_ serial: Data) -> Bool {
        guard serial.count <= 256 * 1024, serial.last == 10,
              let text = String(data: serial, encoding: .utf8) else { return false }
        let frames = text.replacingOccurrences(of: "\r\n", with: "\n")
            .split(separator: "\n").filter { $0.contains("SKIFFLET/") }.map(String.init)
        return frames == expected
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

struct Problem: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}

func fail(_ message: String) -> Never {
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
    let actual = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    guard actual == digest else { throw Problem("digest mismatch for \(name)") }
    return url
}

final class Session: NSObject, VZVirtualMachineDelegate {
    let vm: VZVirtualMachine
    let pipe = Pipe()
    private var serial = Data()
    private var cancelled = false
    private var events: [DispatchSourceProtocol] = []

    init(loader: VZLinuxBootLoader) throws {
        let config = VZVirtualMachineConfiguration()
        config.bootLoader = loader
        config.cpuCount = 2
        config.memorySize = 1024 * 1024 * 1024
        config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
        let console = VZVirtioConsoleDeviceSerialPortConfiguration()
        console.attachment = VZFileHandleSerialPortAttachment(
            fileHandleForReading: nil, fileHandleForWriting: pipe.fileHandleForWriting)
        config.serialPorts = [console]
        try config.validate()
        guard config.networkDevices.isEmpty, config.storageDevices.isEmpty,
              config.directorySharingDevices.isEmpty, config.socketDevices.isEmpty else {
            throw Problem("unexpected host connection")
        }
        vm = VZVirtualMachine(configuration: config)
        super.init()
        vm.delegate = self
    }

    private func drain() {
        let fd = pipe.fileHandleForReading.fileDescriptor
        var buffer = [UInt8](repeating: 0, count: 8192)
        while true {
            let bytes = read(fd, &buffer, buffer.count)
            if bytes <= 0 { return }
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
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { self.cancel() }
            source.resume()
            events.append(source)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 75) { self.cancel() }
        vm.start { result in
            if case .failure(let error) = result { fail("boot failed. \(error.localizedDescription)") }
        }
        dispatchMain()
    }

    func cancel() {
        guard !cancelled else { return }
        cancelled = true
        guard vm.canStop else { fail("session interrupted") }
        vm.stop { _ in fail("session interrupted, guest stopped") }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { fail("shutdown deadline") }
    }

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        drain()
        if serial.range(of: Data("SKIFFLET/1 FAIL".utf8)) != nil {
            fail("guest rejected the trial")
        }
        guard !cancelled, Report.valid(serial) else { fail("guest stopped without complete evidence") }
        print("PASS  One Linux ARM64 boot with systemd and cgroup v2")
        print("PASS  OCI jobs exited with 0 and 42")
        print("PASS  Service handled SIGTERM and exited with 0")
        print("PASS  Both streams verified for all three invocations")
        print("PASS  Cleanup verified and guest powered off")
        exit(0)
    }

    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        fail("guest error. \(error.localizedDescription)")
    }
}

@main
struct CLI {
    static func main() {
        let args = Array(CommandLine.arguments.dropFirst())
        if args == ["self-test"] {
            Report.test()
            print("PASS  Serial report checks")
            return
        }
        if args == ["--help"] || args.isEmpty {
            print("Usage: skifflet-mac doctor | smoke | self-test")
            return
        }
        guard args == ["doctor"] || args == ["smoke"] else { fail("unsupported command") }
        guard getuid() != 0, geteuid() != 0 else { fail("run as an unprivileged user") }
        guard VZVirtualMachine.isSupported else { fail("virtualization unavailable") }
        do {
            let kernel = try checkedInput("Image", kernelSHA)
            let loader = VZLinuxBootLoader(kernelURL: kernel)
            loader.initialRamdiskURL = try checkedInput("guest.cpio.gz", ramdiskSHA)
            loader.commandLine = "console=hvc0 quiet panic=-1 skifflet.guest=arm64 " +
                "systemd.unit=session.service systemd.show_status=false systemd.log_level=warning"
            let session = try Session(loader: loader)
            print("Linux ARM64  ·  2 vCPUs  ·  1 GiB  ·  memory-backed root")
            print("Verified kernel and ramdisk  ·  no network, disks, shares or host sockets")
            if args == ["smoke"] {
                fflush(stdout)
                session.run()
            }
        } catch { fail(String(describing: error)) }
    }
}
