import CryptoKit
import Foundation

func sha256(_ data: Data) -> String {
    SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
}

// One bounded request per delegate. URLSession serializes callbacks. The caller
// waits for completion before reading data and never prints a token or signed URL.
private final class Fetch: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let limit: Int
    private var body = Data()
    private var status = 0
    private var succeeded = false
    private let done = DispatchSemaphore(value: 0)

    init(_ limit: Int) { self.limit = limit }

    func get(_ request: URLRequest) throws -> Data {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForResource = 25
        let session = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        session.dataTask(with: request).resume()
        guard done.wait(timeout: .now() + 30) == .success else { throw Problem("Docker Hub timed out") }
        guard succeeded, status == 200 else { throw Problem("Docker Hub request failed (HTTP \(status))") }
        return body
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        guard response.url?.host == "registry-1.docker.io",
              response.url?.path.contains("/blobs/sha256:") == true,
              let url = request.url, url.scheme == "https", url.host == "production.cloudfront.docker.com",
              url.user == nil, url.password == nil, url.port == nil else {
            completionHandler(nil)
            return
        }
        completionHandler(URLRequest(url: url)) // Never forward the registry bearer token.
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard data.count <= limit - body.count else { dataTask.cancel(); return }
        body.append(data)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        succeeded = error == nil
        done.signal()
    }
}

struct Hub: Decodable {
    struct Object: Decodable {
        let size: Int
        let sha256: String
    }
    let name: String
    let manifest: Object
    let config: Object
    let layer: Object
    var runsCommand: Bool { name != "hello-world" }

    static func selected(_ name: String) throws -> Hub {
        let profiles = try JSONDecoder().decode([Hub].self, from: Data(imageProfiles.utf8))
        guard let image = profiles.first(where: { $0.name == name }) else {
            throw Problem("supported images: alpine, busybox, hello-world")
        }
        return image
    }

    static let output = "3824ba559f64bf1d449ab4ba7a0337b1a57b074a199a5253fa8a89b524c585b0"
    var parts: [(String, Int, String)] {
        [("manifests", manifest.size, manifest.sha256), ("blobs", config.size, config.sha256),
         ("blobs", layer.size, layer.sha256)]
    }

    func check(_ data: Data) throws {
        var offset = 0
        for (_, size, hash) in parts {
            guard offset + size <= data.count,
                  sha256(data.subdata(in: offset..<(offset + size))) == hash else {
                throw Problem("\(name) digest mismatch")
            }
            offset += size
        }
        guard data.count == offset else { throw Problem("unexpected image bytes") }
    }

    func pull() throws -> Data {
        let auth = URL(string: "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/\(name):pull")!
        let reply = try Fetch(32768).get(URLRequest(url: auth))
        guard let dict = try JSONSerialization.jsonObject(with: reply) as? [String: Any],
              let token = dict["token"] as? String, !token.isEmpty else { throw Problem("invalid pull token") }
        var data = Data()
        for (path, length, hash) in parts {
            let url = URL(string: "https://registry-1.docker.io/v2/library/\(name)/\(path)/sha256:\(hash)")!
            var request = URLRequest(url: url)
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
            if path == "manifests" {
                request.setValue("application/vnd.oci.image.manifest.v1+json", forHTTPHeaderField: "Accept")
            }
            let content = try Fetch(length).get(request)
            guard content.count == length, sha256(content) == hash else { throw Problem("invalid Hub object") }
            data.append(content)
        }
        return data
    }

    func image(beside base: URL) throws -> Data {
        let cache = base.deletingLastPathComponent().appendingPathComponent("\(name)-\(manifest.sha256).oci")
        let data: Data
        if FileManager.default.fileExists(atPath: cache.path) {
            let info = try FileManager.default.attributesOfItem(atPath: cache.path)
            guard info[.type] as? FileAttributeType == .typeRegular,
                  info[.size] as? Int == manifest.size + config.size + layer.size else { throw Problem("invalid image cache") }
            data = try Data(contentsOf: cache)
            try check(data)
            if !runsCommand { print("Using verified local image") }
        } else {
            let message = "Pulling docker.io/library/\(name) for linux/arm64/v8"
            if runsCommand { FileHandle.standardError.write(Data((message + "\n").utf8)) }
            else { print(message) }
            fflush(stdout)
            data = try pull()
            try check(data)
            try data.write(to: cache, options: .atomic)
        }
        if !runsCommand { print("Verified hello-world@sha256:\(manifest.sha256)") }
        return data
    }

    // Append a newc segment with fixed paths. No tar member is
    // extracted on the Mac. Linux hands the bundle to the isolated observer.
    func ramdisk(_ base: URL, arguments: [String]) throws -> URL {
        let argv = try JSONEncoder().encode(arguments)
        if runsCommand {
            guard let first = arguments.first, !first.isEmpty, arguments.count <= 64,
                  argv.count <= 16384 else { throw Problem("expected a command, at most 64 words and 16 KiB of JSON") }
            let dirs = ["/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/local/bin", "/usr/local/sbin"]
            let leaf = first.components(separatedBy: "/").last ?? ""
            guard !["", ".", ".."].contains(leaf), first == leaf || dirs.contains(where: { first == $0 + "/" + leaf })
            else { throw Problem("use an image command name or an absolute path in its PATH") }
        } else if !arguments.isEmpty { throw Problem("hello-world takes no arguments") }
        let image = try self.image(beside: base)
        var archive = try Data(contentsOf: base)
        guard sha256(archive) == ramdiskSHA else { throw Problem("ramdisk changed") }
        func pad() { while archive.count % 4 != 0 { archive.append(0) } }
        func entry(_ name: String, _ body: Data, mode: Int) {
            pad()
            let fields = [1, mode, 0, 0, 1, 0, body.count, 0, 0, 0, 0, name.utf8.count + 1, 0]
            let header = "070701" + fields.map { String(format: "%08x", $0) }.joined()
            archive.append(contentsOf: (header + name).utf8)
            archive.append(0)
            pad()
            archive.append(body)
        }
        entry("image/opt/skifflet-stage1/image.oci", image, mode: 0o100444)
        if runsCommand { entry("image/opt/skifflet-stage1/command.json", argv, mode: 0o100444) }
        entry("TRAILER!!!", Data(), mode: 0)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("skifflet-\(UUID().uuidString).cpio")
        try archive.write(to: url, options: .withoutOverwriting)
        return url
    }
}
