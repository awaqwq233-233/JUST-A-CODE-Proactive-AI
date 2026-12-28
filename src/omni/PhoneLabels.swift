// 单帧、本机识别。经标准输入输出收发有限的数据，不执行识别出的内容。
import Vision
import CoreGraphics
import CoreText
import Foundation
import ImageIO

/// 在内存绘制固定的已知型号，安装时真正执行中英文识别模型。
func referenceImage() -> Data? {
    let rgb = CGColorSpaceCreateDeviceRGB()
    guard let context = CGContext(data: nil, width: 640, height: 480, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: rgb, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    context.setFillColor(gray: 1, alpha: 1)
    context.fill(CGRect(x: 0, y: 0, width: 640, height: 480))
    context.setFillColor(gray: 0, alpha: 1)
    let font = CTFontCreateWithName("Helvetica-Bold" as CFString, 36, nil)
    let text = NSAttributedString(string: "MODEL: PX-27", attributes: [
        NSAttributedString.Key(kCTFontAttributeName as String): font
    ])
    let line = CTLineCreateWithAttributedString(text)
    context.textPosition = CGPoint(x: 190, y: 230)
    CTLineDraw(line, context)
    let buffer = NSMutableData()
    guard let image = context.makeImage(),
          let dest = CGImageDestinationCreateWithData(buffer, "public.jpeg" as CFString, 1, nil)
    else { return nil }
    CGImageDestinationAddImage(dest, image, nil)
    return CGImageDestinationFinalize(dest) ? buffer as Data : nil
}

/// 只对小字或未读全的标签再做一次中心放大，不做锐化或生成式补字。
func enlargedCenter(_ image: Data) -> CGImage? {
    guard let provider = CGImageSourceCreateWithData(image as CFData, nil),
          let source = CGImageSourceCreateImageAtIndex(provider, 0, nil),
          source.width == 640, source.height == 480,
          let context = CGContext(data: nil, width: 1024, height: 768, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    context.interpolationQuality = .high
    context.draw(source, in: CGRect(x: -128, y: -96, width: 1280, height: 960))
    return context.makeImage()
}

/// 只返回中央短行与是否应拦截额外查图。外围文字、人脸位置和二维码内容不交给客户端。
struct Reading: Encodable {
    var views = [[String]]()
    var blocked = false
    var category: String?
}

/// 仅本地免费查图需要品类。Vision 的自由标签不会送到搜索引擎。
func category(_ image: Data) throws -> String? {
    let known = ["gamepad": "手柄", "joystick": "手柄", "phone": "手机",
                 "computer_mouse": "鼠标", "computer_keyboard": "键盘", "headphones": "耳机",
                 "watch": "手表", "speakers_music": "音箱", "microphone": "麦克风",
                 "camera": "相机", "laptop": "笔记本电脑", "computer_monitor": "显示器"]
    let request = VNClassifyImageRequest()
    try VNImageRequestHandler(data: image, options: [:]).perform([request])
    let hits = (request.results ?? []).prefix(8).filter { $0.confidence >= 0.20 && known[$0.identifier] != nil }
    guard let best = hits.first, let kind = known[best.identifier],
          !hits.contains(where: { known[$0.identifier] != kind && $0.confidence >= best.confidence * 0.7 })
    else { return nil }
    return kind
}

/// 只解码有明确尺寸上限的单帧 JPEG。外部缩略图和本机取景都不写磁盘。
func checkedImage(_ data: Data) -> CGImage? {
    guard data.count <= 256 * 1024, data.starts(with: [0xff, 0xd8]), data.suffix(2) == Data([0xff, 0xd9]),
          let provider = CGImageSourceCreateWithData(data as CFData, nil),
          CGImageSourceGetCount(provider) == 1,
          let properties = CGImageSourceCopyPropertiesAtIndex(provider, 0, nil) as? [CFString: Any],
          let width = properties[kCGImagePropertyPixelWidth] as? Int,
          let height = properties[kCGImagePropertyPixelHeight] as? Int,
          (64...1024).contains(width), (64...1024).contains(height) else { return nil }
    return CGImageSourceCreateImageAtIndex(provider, 0, nil)
}

/// 远端缩略图只在此有界子进程解码。向本机图像编码器返回固定 224×224 RGBX，失败时保留空位。
func pixels(_ data: Data) -> Data? {
    guard let image = checkedImage(data),
          let context = CGContext(data: nil, width: 224, height: 224, bitsPerComponent: 8,
                                  bytesPerRow: 224 * 4, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue),
          let buffer = context.data else { return nil }
    context.interpolationQuality = .medium
    context.draw(image, in: CGRect(x: 0, y: 0, width: 224, height: 224))
    return Data(bytes: buffer, count: 224 * 224 * 4)
}

/// 固定 Vision 修订号和完整缩放方式，保留两侧握把、边框和镜头等细节。
func feature(_ image: CGImage) throws -> VNFeaturePrintObservation? {
    let request = VNGenerateImageFeaturePrintRequest()
    request.revision = VNGenerateImageFeaturePrintRequestRevision2
    request.imageCropAndScaleOption = .scaleFit
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    return request.results?.first
}

/// 单个目标对一批候选，逐张回收临时对象。损坏图保留空位以免错配标题。
func distances(_ pictures: [Data]) throws -> [Float?] {
    guard (2...33).contains(pictures.count), let photo = checkedImage(pictures[0]),
          let target = try feature(photo) else { throw CocoaError(.fileReadCorruptFile) }
    return pictures.dropFirst().map { bytes in
        autoreleasepool {
            guard let image = checkedImage(bytes), let other = try? feature(image) else { return nil }
            var distance: Float = 0
            do { try target.computeDistance(&distance, to: other) } catch { return nil }
            return distance.isFinite && distance >= 0 ? distance : nil
        }
    }
}

/// 手机号、卡号常被 OCR 拆成带空格或横线的多段，在当前视区内一起检查。
func privateNumber(_ text: String) -> Bool {
    let value = text.precomposedStringWithCompatibilityMapping
    return value.range(of: #"[0-9](?:[\s()‐‑‒–—−-]*[0-9]){7}"#, options: .regularExpression) != nil
}

/// 整幅图先查敏感标记，不能只看型号区域。文字过密或过长时也不允许额外传图。
func privateLine(_ text: String) -> Bool {
    let value = text.precomposedStringWithCompatibilityMapping
    let pattern = #"序列[号號]|密[码碼钥鑰]|[验驗][证證][码碼]|身份[证證]|[账帳][号號]|手[机機][号號]|[邮郵]箱|IMEI|serial|password|\bS/?N\b|\bPIN\b|\S+@\S+\.\S+"#
    return value.utf8.count > 100 || privateNumber(value) || value.range(of: pattern, options: [.regularExpression, .caseInsensitive]) != nil
}

/// 倾斜标签按文字左边缘估计字高。只有首个全图请求同时检查人脸和二维码的存在。
func readLines(_ image: Data, region: CGRect, enlarged: CGImage? = nil,
               latin: Bool, reading: inout Reading) throws -> Bool {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = latin ? ["en-US"] : ["zh-Hans", "en-US"]
    request.minimumTextHeight = enlarged == nil ? 0.025 : 0.014
    request.regionOfInterest = region
    if reading.views.isEmpty {
        let faces = VNDetectFaceRectanglesRequest()
        let codes = VNDetectBarcodesRequest()
        codes.symbologies = [.qr]
        try VNImageRequestHandler(data: image, options: [:]).perform([request, faces, codes])
        reading.blocked = faces.results?.isEmpty != true || codes.results?.isEmpty != true
    } else if let enlarged = enlarged {
        try VNImageRequestHandler(cgImage: enlarged, options: [:]).perform([request])
    } else {
        try VNImageRequestHandler(data: image, options: [:]).perform([request])
    }
    var small = false
    var lines: [String] = []
    // Vision 的框相对本次 regionOfInterest。放大图本身也只包含原图正中 80%。
    let scale: CGFloat = enlarged == nil ? 1 : 0.8
    let width = region.width * scale, height = region.height * scale
    if (request.results?.count ?? 13) > 12 { reading.blocked = true }
    if !reading.blocked, let items = request.results {
        let scan = items.compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        if privateNumber(scan) { reading.blocked = true }
    }
    for result in request.results ?? [] {
        let rect = result.boundingBox
        guard let item = result.topCandidates(1).first else { reading.blocked = true; continue }
        if privateLine(item.string) {
            reading.blocked = true
            continue
        }
        guard abs(rect.midX - 0.5) * width <= 0.21, abs(rect.midY - 0.5) * height <= 0.24,
              item.confidence >= 0.5 else { continue }
        lines.append(item.string)
        let pixels = hypot((result.topLeft.x - result.bottomLeft.x) * 640 * width,
                           (result.topLeft.y - result.bottomLeft.y) * 480 * height)
        if pixels < 16 { small = true }
        if lines.count > 12 { break }
    }
    reading.views.append(lines)
    return small
}

/// 同一隐私门槛和双区域核对用于两种语言设置。任一语言发现风险都不得继续搜索。
func inspect(_ input: Data, latin: Bool) throws -> Reading {
    let outer = CGRect(x: 0, y: 0, width: 1, height: 1)
    let inner = CGRect(x: 0.1, y: 0.1, width: 0.8, height: 0.8)
    var reading = Reading()
    let smallFull = try readLines(input, region: outer, latin: latin, reading: &reading)
    let smallCenter = try readLines(input, region: inner, latin: latin, reading: &reading)
    if (smallFull || smallCenter || reading.views.contains(where: { $0.isEmpty })),
       let zoom = enlargedCenter(input) {
        _ = try readLines(input, region: outer, enlarged: zoom, latin: latin, reading: &reading)
        _ = try readLines(input, region: inner, enlarged: zoom, latin: latin, reading: &reading)
    }
    return reading
}

// 安装和预热分别核对两种语言。只有本地网页搜索可在全部视图无字时补读英文代号。
let probe = CommandLine.arguments.dropFirst().elementsEqual(["--self-test"])
let products = CommandLine.arguments.dropFirst().elementsEqual(["--web-products"])
let compare = CommandLine.arguments.dropFirst().elementsEqual(["--compare"])
let resize = CommandLine.arguments.dropFirst().elementsEqual(["--pixels"])
let input = probe ? (referenceImage() ?? Data()) : FileHandle.standardInput.readDataToEndOfFile()
if compare || resize {
    guard input.count <= 12 * 1024 * 1024,
          let pictures = try? JSONDecoder().decode([Data].self, from: input),
          (1...33).contains(pictures.count)
    else { exit(5) }
    do {
        let encoder = JSONEncoder()
        let data = try resize ? encoder.encode(pictures.map(pixels)) : encoder.encode(distances(pictures))
        FileHandle.standardOutput.write(data)
    } catch { exit(5) }
    exit(0)
}
guard input.count <= 512 * 1024, input.starts(with: [0xff, 0xd8]) else { exit(2) }
do {
    var reading = try inspect(input, latin: false)
    if probe {
        guard privateLine("123 4567 8901"), privateLine("００００-００００-００００"), !privateLine("PX-27")
        else { exit(4) }
        _ = try category(input)
        guard let same = try distances([input, input])[0], same < 0.01, pixels(input)?.count == 224 * 224 * 4
        else { exit(5) }
        let english = try inspect(input, latin: true)
        for check in [reading, english] {
            guard !check.blocked, check.views.allSatisfy({ lines in
                lines.count == 1 && lines[0].replacingOccurrences(of: " ", with: "") == "MODEL:PX-27"
            }) else { exit(4) }
        }
    } else if products && !reading.blocked && reading.views.allSatisfy({ $0.isEmpty }) {
        reading = try inspect(input, latin: true)
    }
    if products && !reading.blocked { reading.category = try? category(input) }
    let data = try JSONEncoder().encode(reading)
    FileHandle.standardOutput.write(data)
} catch {
    exit(3)
}
