import Foundation
import Speech
import AVFoundation

enum STTMode {
    case file(String)
    case live(String)
}

var modeArg = ""
var filePathArg = ""
var outPathArg = ""
var stopFlagArg = ""
var langArg = "en-US"

let args = CommandLine.arguments
var idx = 1
while idx < args.count {
    switch args[idx] {
    case "--file":
        if idx + 1 < args.count { filePathArg = args[idx + 1]; idx += 1 }
        modeArg = "file"
    case "--live":
        modeArg = "live"
    case "--out":
        if idx + 1 < args.count { outPathArg = args[idx + 1]; idx += 1 }
    case "--stop-flag":
        if idx + 1 < args.count { stopFlagArg = args[idx + 1]; idx += 1 }
    case "--lang":
        if idx + 1 < args.count { langArg = args[idx + 1]; idx += 1 }
    default:
        if modeArg.isEmpty && !args[idx].hasPrefix("-") {
            filePathArg = args[idx]
            modeArg = "file"
        }
    }
    idx += 1
}

let writeQueue = DispatchQueue(label: "edu.vit.aura.speech.writer")

func emit(_ obj: [String: Any]) {
    writeQueue.sync {
        guard let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
              var line = String(data: data, encoding: .utf8) else { return }
        line += "\n"
        if outPathArg.isEmpty {
            if let d = line.data(using: .utf8) {
                FileHandle.standardOutput.write(d)
            }
            return
        }
        let outURL = URL(fileURLWithPath: outPathArg)
        if !FileManager.default.fileExists(atPath: outPathArg) {
            FileManager.default.createFile(atPath: outPathArg, contents: nil, attributes: nil)
        }
        if let fh = try? FileHandle(forWritingTo: outURL) {
            fh.seekToEndOfFile()
            if let d = line.data(using: .utf8) {
                fh.write(d)
            }
            try? fh.close()
        }
    }
}

func emitErrorAndExit(_ code: String, _ message: String, status: Int32 = 0) -> Never {
    emit(["event": "error", "code": code, "message": message])
    exit(status)
}

func resolveRecognizer(preferredLang: String) -> SFSpeechRecognizer? {
    let preferredLocale = Locale(identifier: preferredLang)
    if let r = SFSpeechRecognizer(locale: preferredLocale), r.isAvailable {
        return r
    }
    return SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
}

if modeArg.isEmpty {
    emitErrorAndExit("usage", "Usage: AURASpeech --live --out <jsonl> --stop-flag <path> | --file <audio> --out <jsonl>", status: 1)
}

SFSpeechRecognizer.requestAuthorization { authStatus in
    guard authStatus == .authorized else {
        emitErrorAndExit(
            "not-allowed",
            "Speech recognition permission denied. Allow AURASpeech under System Settings > Privacy & Security > Speech Recognition."
        )
    }

    guard let recognizer = resolveRecognizer(preferredLang: langArg), recognizer.isAvailable else {
        emitErrorAndExit("unavailable", "Apple Speech Recognition is currently unavailable on this Mac.")
    }

    if !recognizer.supportsOnDeviceRecognition {
        emitErrorAndExit(
            "no-on-device",
            "Offline on-device dictation assets are not enabled on this Mac. Enable Dictation once in System Settings > Keyboard > Dictation."
        )
    }

    if modeArg == "file" {
        guard !filePathArg.isEmpty, FileManager.default.fileExists(atPath: filePathArg) else {
            emitErrorAndExit("missing-file", "Audio file not found: \(filePathArg)", status: 1)
        }
        let req = SFSpeechURLRecognitionRequest(url: URL(fileURLWithPath: filePathArg))
        req.requiresOnDeviceRecognition = true
        req.shouldReportPartialResults = false
        var finished = false
        recognizer.recognitionTask(with: req) { result, error in
            if finished { return }
            if let res = result {
                let text = res.bestTranscription.formattedString.trimmingCharacters(in: .whitespacesAndNewlines)
                if res.isFinal {
                    finished = true
                    emit(["event": "final", "text": text])
                    exit(0)
                }
            } else if let err = error {
                finished = true
                emitErrorAndExit("recognition-error", err.localizedDescription)
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 20.0) {
            if !finished {
                emitErrorAndExit("timeout", "Offline audio transcription timed out.")
            }
        }
        return
    }

    // Live hardware microphone streaming mode
    AVCaptureDevice.requestAccess(for: .audio) { micGranted in
        guard micGranted else {
            emitErrorAndExit(
                "not-allowed",
                "Microphone access denied. Allow microphone access under System Settings > Privacy & Security > Microphone."
            )
        }

        DispatchQueue.main.async {
            let audioEngine = AVAudioEngine()
            let inputNode = audioEngine.inputNode
            let inputFormat = inputNode.outputFormat(forBus: 0)
            guard inputFormat.sampleRate > 0 && inputFormat.channelCount > 0 else {
                emitErrorAndExit("audio-capture", "No usable microphone audio input detected. Check Sound Settings.")
            }

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            request.requiresOnDeviceRecognition = true

            var lastTranscript = ""
            var lastHeardAt = Date()
            var hasStopped = false
            var task: SFSpeechRecognitionTask?

            let finalizeAndExit: () -> Void = {
                if hasStopped { return }
                hasStopped = true
                audioEngine.stop()
                inputNode.removeTap(onBus: 0)
                request.endAudio()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.55) {
                    emit(["event": "final", "text": lastTranscript.trimmingCharacters(in: .whitespacesAndNewlines)])
                    task?.cancel()
                    exit(0)
                }
            }

            inputNode.installTap(onBus: 0, bufferSize: 1024, format: inputFormat) { buffer, _ in
                request.append(buffer)
            }

            audioEngine.prepare()
            do {
                try audioEngine.start()
            } catch {
                inputNode.removeTap(onBus: 0)
                emitErrorAndExit("audio-capture", "Could not open microphone stream: \(error.localizedDescription)")
            }

            emit(["event": "listening", "on_device": true])

            task = recognizer.recognitionTask(with: request) { result, error in
                if let res = result {
                    let clean = res.bestTranscription.formattedString.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !clean.isEmpty && clean != lastTranscript {
                        lastTranscript = clean
                        lastHeardAt = Date()
                        emit(["event": "partial", "text": clean])
                    }
                    if res.isFinal && !hasStopped {
                        hasStopped = true
                        audioEngine.stop()
                        inputNode.removeTap(onBus: 0)
                        emit(["event": "final", "text": lastTranscript])
                        exit(0)
                    }
                } else if let err = error, !hasStopped {
                    if !lastTranscript.isEmpty {
                        finalizeAndExit()
                    } else {
                        hasStopped = true
                        audioEngine.stop()
                        inputNode.removeTap(onBus: 0)
                        emitErrorAndExit("recognition-error", err.localizedDescription)
                    }
                }
            }

            let pollTimer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { _ in
                if !stopFlagArg.isEmpty && FileManager.default.fileExists(atPath: stopFlagArg) {
                    finalizeAndExit()
                    return
                }
                if !lastTranscript.isEmpty && Date().timeIntervalSince(lastHeardAt) >= 1.35 {
                    finalizeAndExit()
                }
            }
            RunLoop.main.add(pollTimer, forMode: .common)

            DispatchQueue.main.asyncAfter(deadline: .now() + 45.0) {
                finalizeAndExit()
            }
        }
    }
}

RunLoop.main.run()
