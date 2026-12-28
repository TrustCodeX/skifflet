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
              response.url?.path.hasPrefix("/v2/library/hello-world/blobs/") == true,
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

enum Hub {
    static let manifest = "5099b89d7666cc2186cad769ddc262ddc7c335b33f5fe79f9ffe50a01282b23e"
    static let output = "3824ba559f64bf1d449ab4ba7a0337b1a57b074a199a5253fa8a89b524c585b0"
    // The guest also follows and checks the descriptors inside the manifest.
    static let parts = [
        ("manifests", 1027, manifest),
        ("blobs", 592, "eb84fdc6f2a3a064445bb2a2fbc89c515666c428d6c96b6ab68a4cd218819688"),
        ("blobs", 3149, "58dee6a49ef1c01bb8a00180d70f55b3527c8e7326a05b3c5135c4ff60cfb6d6"),
    ]

    static func check(_ data: Data) throws {
        var offset = 0
        for (_, size, hash) in parts {
            guard offset + size <= data.count,
                  sha256(data.subdata(in: offset..<(offset + size))) == hash else {
                throw Problem("hello-world digest mismatch")
            }
            offset += size
        }
        guard data.count == offset else { throw Problem("unexpected image bytes") }
    }

    static func pull() throws -> Data {
        let auth = URL(string: "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/hello-world:pull")!
        let reply = try Fetch(32768).get(URLRequest(url: auth))
        guard let dict = try JSONSerialization.jsonObject(with: reply) as? [String: Any],
              let token = dict["token"] as? String, !token.isEmpty else { throw Problem("invalid pull token") }
        var data = Data()
        for (path, length, hash) in parts {
            let url = URL(string: "https://registry-1.docker.io/v2/library/hello-world/\(path)/sha256:\(hash)")!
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

    static func image(beside base: URL) throws -> Data {
        let cache = base.deletingLastPathComponent().appendingPathComponent("hello-world-\(manifest).oci")
        let data: Data
        if FileManager.default.fileExists(atPath: cache.path) {
            let info = try FileManager.default.attributesOfItem(atPath: cache.path)
            guard info[.type] as? FileAttributeType == .typeRegular,
                  info[.size] as? Int == 4768 else { throw Problem("invalid image cache") }
            data = try Data(contentsOf: cache)
            try check(data)
            print("Using verified local image")
        } else {
            print("Pulling docker.io/library/hello-world for linux/arm64/v8")
            fflush(stdout)
            data = try pull()
            try check(data)
            try data.write(to: cache, options: .atomic)
        }
        print("Verified hello-world@sha256:\(manifest)")
        return data
    }

    // Append a newc segment with a single constant path. No tar member is
    // extracted on the Mac. Linux hands the bundle to the isolated observer.
    static func ramdisk(_ base: URL) throws -> URL {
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
        entry("TRAILER!!!", Data(), mode: 0)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("skifflet-\(UUID().uuidString).cpio")
        try archive.write(to: url, options: .withoutOverwriting)
        return url
    }
}
