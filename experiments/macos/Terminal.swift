import Darwin
import Foundation

// The Mac only accepts framed output from the observer. It never receives
// the PTY master. Keep the original termios for every ordinary process exit.
private var savedTerminal: termios?

func restoreTerminal() {
    if var saved = savedTerminal {
        _ = tcsetattr(STDIN_FILENO, TCSAFLUSH, &saved)
        savedTerminal = nil
    }
}

// Pass printable UTF-8, line editing and a small set of cursor movements.
// No terminal responses, OSC clipboard writes, device control or C1 escapes.
struct LineDisplay {
    private var pending = Data()
    private enum Mode { case normal, escape, csi, string, terminator }
    private var mode = Mode.normal
    private var parameters = ""

    mutating func render(_ bytes: Data) -> Data {
        guard !bytes.isEmpty else { return Data() }
        pending.append(bytes)
        var split = pending.count
        for count in 1...min(4, pending.count) {
            let lead = pending[split - count]
            if lead & 0xc0 == 0x80 { continue }
            let length = lead >= 0xf0 ? 4 : lead >= 0xe0 ? 3 : lead >= 0xc0 ? 2 : 1
            if count < length { split -= count }
            break
        }
        let text = String(decoding: pending.prefix(split), as: UTF8.self)
        pending = Data(pending.dropFirst(split))
        var out = ""
        for scalar in text.unicodeScalars {
            let value = scalar.value
            switch mode {
            case .normal:
                if value == 27 {
                    mode = .escape
                } else if [8, 9, 10, 13].contains(value) || !CharacterSet.controlCharacters.contains(scalar) {
                    out.unicodeScalars.append(scalar)
                }
            case .escape:
                switch scalar {
                case "[": parameters = ""; mode = .csi
                case "]", "P", "^", "_", "X": mode = .string
                default: mode = .normal
                }
            case .csi:
                if (0x40...0x7e).contains(value) {
                    if "ABCDK".unicodeScalars.contains(scalar) && parameters.utf8.count <= 4 &&
                        parameters.utf8.allSatisfy({ (48...57).contains($0) }) {
                        out += "\u{1b}[" + parameters
                        out.unicodeScalars.append(scalar)
                    }
                    mode = .normal
                } else if parameters.utf8.count < 5 {
                    parameters.unicodeScalars.append(scalar)
                }
            case .string, .terminator:
                if value == 7 || (mode == .terminator && scalar == "\\") {
                    mode = .normal
                } else if value == 10 || value == 13 {
                    mode = .normal
                    out.unicodeScalars.append(scalar)
                } else {
                    mode = value == 27 ? .terminator : .string
                }
            }
        }
        return Data(out.utf8)
    }
}

final class ShellTerminal {
    let input = Pipe()
    private var buffer = Data()
    private var display = LineDisplay()
    private var events: [DispatchSourceProtocol] = []
    private var delivered = 0
    private var sent = 0
    private var diagnostics = 0
    private enum Phase { case boot, ready, live, exited, clean }
    private var phase = Phase.boot
    private var result: Int32?
    private var message: String?
    var abort: (() -> Void)?
    var awaitingAttach: Bool { phase == .boot || phase == .ready }

    static func test() {
        var display = LineDisplay()
        let raw = "aλ\u{1b}]52;c;untrusted\u{7}\u{1b}Pprivate\u{1b}\\\u{1b}[6n\u{1b}[1;31mx\u{1b}[2D"
        let rendered = raw.utf8.reduce(into: Data()) { output, byte in
            output.append(display.render(Data([byte])))
        }
        precondition(rendered == Data("aλx\u{1b}[2D".utf8))
        let session = ShellTerminal()
        precondition((try? session.record("SKIFFLET/1 CLEAN 1")) == nil)
        session.phase = .live
        for bad in ["DATA 1 YQ==", "DATA 0 -", "EXIT exit 256 0", "EXIT timeout 0 0", "EXIT exit 0 1"] {
            precondition((try? session.record("SKIFFLET/1 " + bad)) == nil)
        }
        try! session.record("SKIFFLET/1 EXIT exit 42 0")
        try! session.record("SKIFFLET/1 CLEAN 1")
        precondition(session.phase == .clean && session.result == 42)
        precondition((try? session.record("SKIFFLET/1 CLEAN 1")) == nil)
    }

    static func requireTTY() throws {
        guard isatty(0) == 1, isatty(1) == 1, tcgetpgrp(0) == getpgrp() else {
            throw Problem("run -it needs a foreground terminal on stdin and stdout")
        }
    }

    private func transmit(_ frame: String) throws {
        let fd = input.fileHandleForWriting.fileDescriptor
        let data = Data((frame + "\n").utf8)
        let count = data.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
        guard count == data.count else { throw Problem("terminal input stalled") }
    }

    private func resize() throws {
        var window = winsize()
        guard ioctl(0, TIOCGWINSZ, &window) == 0 else { throw Problem("cannot read terminal size") }
        let rows = window.ws_row == 0 ? 24 : min(window.ws_row, 4096)
        let cols = window.ws_col == 0 ? 80 : min(window.ws_col, 4096)
        try transmit("S \(rows) \(cols)")
    }

    private func attach() throws {
        try Self.requireTTY()
        let writer = input.fileHandleForWriting.fileDescriptor
        var settings = termios()
        guard fcntl(writer, F_SETFL, O_NONBLOCK) == 0,
              tcgetattr(0, &settings) == 0 else { throw Problem("terminal setup failed") }
        signal(SIGPIPE, SIG_IGN)
        signal(SIGTSTP, SIG_IGN)
        atexit { restoreTerminal() }
        savedTerminal = settings
        cfmakeraw(&settings)
        guard tcsetattr(0, TCSAFLUSH, &settings) == 0 else { throw Problem("cannot enter raw mode") }
        try resize()
        let reader = DispatchSource.makeReadSource(fileDescriptor: 0, queue: .main)
        reader.setEventHandler { [weak self] in
            guard let self, self.phase == .live else { return }
            var bytes = [UInt8](repeating: 0, count: 1024)
            let count = read(0, &bytes, bytes.count)
            if count <= 0 || bytes.prefix(count).contains(29) { self.abort?(); return }
            self.sent += count
            guard self.sent <= 256 * 1024 else { self.abort?(); return }
            do { try self.transmit("I " + Data(bytes.prefix(count)).base64EncodedString()) }
            catch { self.abort?() }
        }
        reader.resume()
        events.append(reader)
        signal(SIGWINCH, SIG_IGN)
        let resize = DispatchSource.makeSignalSource(signal: SIGWINCH, queue: .main)
        resize.setEventHandler { [weak self] in
            guard let self, self.phase == .live else { return }
            do { try self.resize() } catch { self.abort?() }
        }
        resize.resume()
        events.append(resize)
    }

    func close() {
        for event in events { event.cancel() }
        events.removeAll()
        restoreTerminal()
    }

    func consume(_ bytes: ArraySlice<UInt8>) throws {
        buffer.append(contentsOf: bytes)
        while let end = buffer.firstIndex(of: 10) {
            var row = buffer[..<end]
            if row.last == 13 { row = row.dropLast() }
            let line = String(decoding: row, as: UTF8.self)
            buffer.removeSubrange(...end)
            if line.contains("SKIFFLET/") {
                try record(line)
            } else {
                diagnostics += line.utf8.count + 1
                guard diagnostics <= 256 * 1024 else { throw Problem("excess console diagnostics") }
            }
        }
        guard buffer.count <= 8192 else { throw Problem("unterminated console record") }
    }

    private func record(_ line: String) throws {
        let fields = line.components(separatedBy: " ")
        let invalid = Problem("unexpected terminal record")
        guard fields.count >= 2, fields[0] == "SKIFFLET/1" else { throw invalid }
        switch (phase, fields[1]) {
        case (.boot, "READY") where line == Report.expected[0]: phase = .ready
        case (.ready, "ATTACH") where line == "SKIFFLET/1 ATTACH alpine":
            try attach()
            phase = .live
        case (.live, "DATA"):
            guard fields.count == 4, fields[2] == String(delivered),
                  let data = Data(base64Encoded: fields[3]), data.base64EncodedString() == fields[3],
                  (1...1024).contains(data.count), delivered + data.count <= 1024 * 1024 else { throw invalid }
            delivered += data.count
            try FileHandle.standardOutput.write(contentsOf: display.render(data))
        case (.live, "EXIT"):
            guard fields.count == 5, fields[4] == String(delivered),
                  let code = Int32(fields[3]), (0...255).contains(code) else { throw invalid }
            switch fields[2] {
            case "exit": break
            case "signal" where code > 128: message = "shell killed by signal \(code - 128)"
            case "timeout" where code == 124: message = "shell exceeded 10 minutes"
            case "overflow" where code == 125: message = "shell exceeded 1 MiB of output"
            default: throw invalid
            }
            result = code
            phase = .exited
            close()
            DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self] in self?.abort?() }
        case (.exited, "CLEAN") where line == "SKIFFLET/1 CLEAN 1": phase = .clean
        case (_, "FAIL"): throw Problem("guest rejected the terminal session")
        default: throw invalid
        }
    }

    func finish() -> Never {
        close()
        guard phase == .clean, buffer.isEmpty, let result else { fail("incomplete terminal evidence") }
        if let message { FileHandle.standardError.write(Data("skifflet: \(message)\n".utf8)) }
        exit(result)
    }
}
