import Foundation
import AppKit
import Vision

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("Usage: aura-ocr <image-path> [--classify]\n", stderr)
    exit(1)
}

let path = args[1]
let withClassify = args.contains("--classify")

guard let nsImage = NSImage(contentsOfFile: path),
      let cgImage = nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fputs("Failed to load image\n", stderr)
    exit(1)
}

let ocrReq = VNRecognizeTextRequest()
ocrReq.recognitionLevel = .accurate
ocrReq.usesLanguageCorrection = true

var requests: [VNRequest] = [ocrReq]
var clsReq: VNClassifyImageRequest?
if withClassify {
    let req = VNClassifyImageRequest()
    clsReq = req
    requests.append(req)
}

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform(requests)
} catch {
    fputs("OCR error: \(error.localizedDescription)\n", stderr)
    exit(1)
}

let ocrLines = (ocrReq.results ?? []).compactMap { $0.topCandidates(1).first?.string }
let ocrText = ocrLines.joined(separator: "\n")

if withClassify {
    let observations = (clsReq?.results ?? [])
        .filter { $0.confidence >= 0.15 }
        .sorted { $0.confidence > $1.confidence }
        .prefix(6)
    let labels = observations.map { obs -> String in
        let cleanId = obs.identifier.replacingOccurrences(of: "_", with: " ")
        let pct = Int((Double(obs.confidence) * 100.0).rounded())
        return "\(cleanId) (\(pct)%)"
    }
    let payload: [String: Any] = ["ocr": ocrText, "labels": labels]
    if let jsonData = try? JSONSerialization.data(withJSONObject: payload, options: []),
       let jsonStr = String(data: jsonData, encoding: .utf8) {
        print(jsonStr)
    } else {
        print("{\"ocr\":\"\",\"labels\":[]}")
    }
} else {
    print(ocrText)
}
