import Darwin
import Foundation
import Virtualization

// The guest sends object names. It cannot select a URL, headers or curl flags.
// The listener belongs to this VM and never binds a host TCP port.
final class AlpineGateway: NSObject, VZVirtioSocketListenerDelegate, @unchecked Sendable {
    private let listener = VZVirtioSocketListener()
    private let worker = DispatchQueue(label: "skifflet.alpine")
    private var connections: [Int32: VZVirtioSocketConnection] = [:] // VM queue
    private var remaining = 48
    private var budget = 16 * 1024 * 1024 // worker queue
    private let lock = NSLock()
    private var active: Process?
    private var stopped = false

    static func test() {
        let base = "/v3.25/main/aarch64/"
        precondition(destination("/example")?.0 == "example.com")
        precondition(destination(base + "APKINDEX.tar.gz")?.0 == "cdn.alpinelinux.org")
        precondition(destination(base + "curl-8.24.0-r0.apk")?.0 == "cdn.alpinelinux.org")
        for bad in ["http://127.0.0.1", "/example?a", "//example.com/", base + "../Packages.adb",
                    base + "curl-8.24.0-r0.apk\n", base + "bash-5.3-r0.apk",
                    base + "curl-8.24.0-r0.apk?x", base + "%2f", "/v3.25/main/x86_64/Packages.adb"] {
            precondition(destination(bad) == nil)
        }
        precondition(isPublic("93.184.216.34"))
        for address in ["localhost", "::1", "0.0.0.0", "10.1.2.3", "127.0.0.1", "169.254.169.254",
                        "100.64.0.1", "172.16.0.1", "192.168.1.1", "192.0.2.1", "198.19.1.1",
                        "198.51.100.1", "203.0.113.1", "224.1.1.1", "255.255.255.255"] {
            precondition(!isPublic(address))
        }
        precondition(checkedBody(Data("body200".utf8), limit: 4) == Data("body".utf8))
        for bad in ["", "200", "redirect302", "missing404", "excess200"] {
            precondition(checkedBody(Data(bad.utf8), limit: 4) == nil)
        }
    }

    func install(on vm: VZVirtualMachine) throws {
        guard let device = vm.socketDevices.first as? VZVirtioSocketDevice else {
            throw Problem("missing package transport")
        }
        listener.delegate = self
        device.setSocketListener(listener, forPort: 19019)
    }

    func stop() {
        lock.lock()
        defer { lock.unlock() }
        stopped = true
        if let active, active.isRunning { active.terminate() }
    }

    func listener(_ listener: VZVirtioSocketListener,
                  shouldAcceptNewConnection connection: VZVirtioSocketConnection,
                  from socketDevice: VZVirtioSocketDevice) -> Bool {
        let fd = connection.fileDescriptor
        guard fd >= 0, remaining > 0, connections.count < 4 else { return false }
        remaining -= 1
        connections[fd] = connection
        worker.async {
            self.reply(fd)
            DispatchQueue.main.async { self.connections.removeValue(forKey: fd)?.close() }
        }
        return true
    }

    static func destination(_ path: String) -> (String, String)? {
        if path == "/example" { return ("example.com", "/") }
        let prefix = "/v3.25/main/aarch64/"
        guard path.hasPrefix(prefix), path.utf8.count <= 128 else { return nil }
        let file = String(path.dropFirst(prefix.count))
        let package = #"\A(curl|libcurl|brotli-libs|libidn2|libunistring|nghttp2-libs|libpsl|zstd-libs|c-ares)-[0-9]+(\.[0-9]+){1,4}-r[0-9]+\.apk\z"#
        guard file == "APKINDEX.tar.gz" || file == "Packages.adb" ||
                file.range(of: package, options: .regularExpression) != nil else { return nil }
        return ("cdn.alpinelinux.org", path)
    }

    // Choose a public IPv4 address once and pin that address for the transfer.
    // Never let a subsequent DNS lookup change the destination.
    static func isPublic(_ address: String) -> Bool {
        var ip = in_addr()
        guard inet_pton(AF_INET, address, &ip) == 1 else { return false }
        let v = UInt32(bigEndian: ip.s_addr)
        let a = v >> 24, b = (v >> 16) & 255, c = (v >> 8) & 255
        return a > 0 && a < 224 && ![10, 127].contains(a)
            && !(a == 100 && (64...127).contains(b))
            && !(a == 169 && b == 254)
            && !(a == 172 && (16...31).contains(b))
            && !(a == 192 && (b == 0 || b == 168 || (b == 88 && c == 99)))
            && !(a == 198 && (b == 18 || b == 19 || (b == 51 && c == 100)))
            && !(a == 203 && b == 0 && c == 113)
    }

    private static func resolve(_ host: String) -> String? {
        var hints = addrinfo()
        hints.ai_family = AF_INET
        hints.ai_socktype = SOCK_STREAM
        var first: UnsafeMutablePointer<addrinfo>?
        guard getaddrinfo(host + ".", nil, &hints, &first) == 0, let first else { return nil }
        defer { freeaddrinfo(first) }
        var buffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
        guard getnameinfo(first.pointee.ai_addr, first.pointee.ai_addrlen, &buffer,
                          socklen_t(buffer.count), nil, 0, NI_NUMERICHOST) == 0 else { return nil }
        let ip = String(cString: buffer)
        return isPublic(ip) ? ip : nil
    }

    private static func checkedBody(_ data: Data, limit: Int) -> Data? {
        guard data.count > 3, data.count <= limit + 3, data.suffix(3) == Data("200".utf8) else { return nil }
        return data.dropLast(3)
    }

    private func download(_ path: String) -> Data? {
        guard let (host, object) = Self.destination(path), let ip = Self.resolve(host) else { return nil }
        let limit = min(budget, host == "example.com" ? 65536 : 2 * 1024 * 1024)
        guard limit > 0 else { return nil }
        let job = Process(), pipe = Pipe()
        job.executableURL = URL(fileURLWithPath: "/usr/bin/curl")
        job.environment = [:]
        job.currentDirectoryURL = URL(fileURLWithPath: "/")
        job.standardInput = FileHandle.nullDevice
        job.standardError = FileHandle.nullDevice
        job.standardOutput = pipe
        // -q must come first. No user configuration, redirects or proxy.
        job.arguments = ["-q", "--silent", "--fail", "--proto", "=https", "--noproxy", "*",
                         "--connect-timeout", "5", "--max-time", "15", "--max-filesize", String(limit),
                         "--resolve", "\(host):443:\(ip)", "--write-out", "%{http_code}",
                         "https://\(host)\(object)"]
        do {
            lock.lock()
            defer { lock.unlock() }
            guard !stopped else { return nil }
            try job.run()
            active = job
        } catch { return nil }
        defer {
            pipe.fileHandleForReading.closeFile()
            if job.isRunning { job.terminate() }
            job.waitUntilExit()
            lock.lock()
            active = nil
            lock.unlock()
        }
        var data = Data()
        while let chunk = try? pipe.fileHandleForReading.read(upToCount: 65536), !chunk.isEmpty {
            guard data.count + chunk.count <= limit + 3 else { return nil }
            data.append(chunk)
        }
        job.waitUntilExit()
        guard job.terminationStatus == 0, let body = Self.checkedBody(data, limit: limit) else { return nil }
        budget -= body.count
        return body
    }

    private func reply(_ fd: Int32) {
        var timeout = timeval(tv_sec: 5, tv_usec: 0)
        let size = socklen_t(MemoryLayout<timeval>.size)
        guard fcntl(fd, F_SETFL, 0) == 0,
              setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, size) == 0,
              setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, size) == 0 else { return }
        let link = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
        func readExact(_ n: Int) -> Data? {
            var data = Data()
            while data.count < n {
                guard let part = try? link.read(upToCount: n - data.count), !part.isEmpty else { return nil }
                data.append(part)
            }
            return data
        }
        guard let header = readExact(4) else { return }
        let n = header.reduce(0) { ($0 << 8) | Int($1) }
        guard (1...128).contains(n), let data = readExact(n), let path = String(data: data, encoding: .ascii)
        else { return }
        let bytes = download(path) ?? Data()
        var length = UInt32(bytes.count).bigEndian
        try? link.write(contentsOf: withUnsafeBytes(of: &length) { Data($0) } + bytes)
    }
}
