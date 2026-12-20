// 单帧、本机识别。经标准输入输出收发有限的数据，不执行识别出的内容。
import Foundation
import Vision

/// 只识别中央标签附近的短行，忽略置信度低、偏离中心及过小的文字。
func readLines(_ image: Data, region: CGRect) throws -> [String] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.minimumTextHeight = 0.025
    request.regionOfInterest = region
    try VNImageRequestHandler(data: image, options: [:]).perform([request])
    var lines: [String] = []
    for result in request.results ?? [] {
        let rect = result.boundingBox
        guard abs(rect.midX - 0.5) <= 0.21, abs(rect.midY - 0.5) <= 0.24,
              let item = result.topCandidates(1).first, item.confidence >= 0.5,
              item.string.utf8.count <= 100 else { continue }
        lines.append(item.string)
        if lines.count > 12 { return [] }
    }
    return lines
}

let input = FileHandle.standardInput.readDataToEndOfFile()
guard input.count <= 512 * 1024, input.starts(with: [0xff, 0xd8]) else { exit(2) }
do {
    let full = try readLines(input, region: CGRect(x: 0, y: 0, width: 1, height: 1))
    let center = try readLines(input, region: CGRect(x: 0.1, y: 0.1, width: 0.8, height: 0.8))
    let data = try JSONEncoder().encode([full, center])
    FileHandle.standardOutput.write(data)
} catch {
    exit(3)
}
