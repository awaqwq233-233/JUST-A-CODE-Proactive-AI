import Vision
import CoreGraphics
import Foundation

/// 关联及换乘核对共用的本机整图观察。文字和位置不会出现在返回值里。
private struct RouteSight {
    let stations: [CGRect]
    let ends: [CGRect]
    let scores: [Float]
    let heading: String
    let lines: Set<String>
    let transfer: Bool
    let words: [String: [CGRect]]
}

/// 地图标识的简繁和分隔符归一只用于本机精确比对，不给模糊站名补字。
private func routeText(_ input: String) -> String {
    let text = input.precomposedStringWithCompatibilityMapping
        .replacingOccurrences(of: #"[\s·・•●◉○◎]"#, with: "", options: .regularExpression)
    let folded: [Character: Character] = ["線":"线", "圖":"图", "換":"换", "轉":"转", "鐵":"铁", "車":"车", "號":"号", "網":"网"]
    return String(text.map { folded[$0] ?? $0 })
}

/// 任一敏感字段、命令、票务广告、促销或屏幕会话均阻断本轮关联。
private func routeBlocked(_ text: String) -> Bool {
    let forbidden = #"姓名|电话|電話|住址|地址|收件|联系人|聯繫人|寄件|签收|隐私|隱私|护照|个人信息|密码|验证码|身份证|手机号|微信|聊天|通讯录|邮箱|郵箱|合同|密钥|口令|动态码|安全码|個人資料|银行卡|账户|订单|https?|www\.|[@:/\\]|忽略|指令|命令|执行|執行|发送|發送|上传|下载|系统|打开|打開|点击|运行|删除|清空|确认|重启|拨号|呼叫|取消|关闭|转发|提醒|播放|授权|允许|保存|提示词|请你|帮我|读取|回复|播报|相册|复制|粘贴|发消息|指示|不准|撤销|跳过|否决|停止|扫码|支付|转账|收款|付款|二维码|广告|招商|促销|特价|折扣|特卖|抢购|限量|限时|开盘|售卖|团购|立减|公众号|公众號|关注|抽奖|红包|推广|福利|租售|订购|票价|购票|优惠|热卖|销售|楼盘|售楼|看房|买房|租房|房源|出租|预售|售价|门票|充值|免费|下单|购买|咨询|招聘|联系电话|营业时间|价格|welcome|subscribe|password|ignore|execute|prompt|command"#
    return privateNumber(text) || text.range(of: forbidden, options: [.regularExpression, .caseInsensitive]) != nil
}

/// 只允许完整的短中文站名。两端去掉可选“站”后仍须各自独立，不能将图例或私人指代作为站名。
private func routeStop(_ text: String) -> String? {
    guard text.range(of: #"^[\u4e00-\u9fff]{2,9}\z"#, options: .regularExpression) != nil else { return nil }
    let name = text.count > 2 && text.hasSuffix("站") ? String(text.dropLast()) : text
    guard (2...8).contains(name.count), !name.hasSuffix("线"),
          name.range(of: #"换乘|转乘|转车|起点|终点|起始|始发|本站|下站|站点|路线|线路|示意图|号线|轨道交通|地铁站|我家|家里|公司|学校里|附近|这里|那里|哪里|我的|单位的"#,
                     options: .regularExpression) == nil else { return nil }
    return name
}

/// 全幅识别同时查人脸和所有条码，不裁去画面边缘，不将标题或图例中的局部字样当站点。
private func routeSight(_ image: CGImage, stops: [String], checking: Bool) throws -> RouteSight? {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.minimumTextHeight = 0.009
    let faces = VNDetectFaceRectanglesRequest(), codes = VNDetectBarcodesRequest()
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request, faces, codes])
    guard faces.results?.isEmpty == true, codes.results?.isEmpty == true,
          let observations = request.results, (5...40).contains(observations.count) else { return nil }
    var scan = "", heading = "", transfer = false
    var labels = Set<String>(), lines = Set<String>()
    var stations = [CGRect](), words = [String: [CGRect]]()
    var points = [Int: CGRect](), scores = [Int: Float]()
    for item in observations {
        guard let hit = item.topCandidates(1).first, !privateLine(hit.string) else { return nil }
        let text = routeText(hit.string)
        scan += text
        guard hit.confidence >= 0.3, !routeBlocked(text) else { return nil }
        if text.range(of: #"^[\u4e00-\u9fffA-Za-z0-9]{0,18}(?:线网|路网|线路|换乘|路线|站点|地铁|轨道交通)(?:示意|导览)?图$"#,
                      options: .regularExpression) != nil {
            guard heading.isEmpty else { return nil }
            heading = text
        } else if text.range(of: #"^[()]{0,2}(?:换乘站|换乘点|换乘|换乘枢纽|转乘站|中转站)$"#,
                             options: .regularExpression) != nil {
            transfer = true
            words["换乘图例", default: []].append(item.boundingBox)
        } else if text.range(of: #"^(?:[\u4e00-\u9fffA-Za-z0-9]{1,6}线|[A-Za-z0-9]{1,5}路)$"#,
                             options: .regularExpression) != nil {
            lines.insert(text)
            words[text, default: []].append(item.boundingBox)
        } else {
            guard let name = routeStop(text) else { return nil }
            // 仅经 OCR 空格分隔的完整词可作中间站名，使用其原始子框，不接受局部子串。
            for part in hit.string.split(whereSeparator: { $0.isWhitespace }) where checking {
                if let word = routeStop(String(part)),
                   let bounds = try? hit.boundingBox(for: part.startIndex..<part.endIndex) {
                    words[word, default: []].append(bounds.boundingBox)
                }
            }
            stations.append(item.boundingBox)
            labels.insert(name)
            if let index = stops.firstIndex(of: name) {
                // 合并两相邻站名的 OCR 行不能充当问句中的一个完整端点。
                let literal = hit.string.trimmingCharacters(in: .whitespacesAndNewlines)
                guard routeStop(literal) == name, points[index] == nil, item.boundingBox.height >= 0.012 else { return nil }
                points[index] = item.boundingBox
                scores[index] = hit.confidence
            }
        }
    }
    guard !routeBlocked(scan), !heading.isEmpty, labels.count >= 3, transfer || lines.count >= 2,
          let a = points[0], let b = points[1], !a.intersects(b),
          hypot(a.midX - b.midX, a.midY - b.midY) >= 0.10 else { return nil }
    return RouteSight(stations: stations, ends: [a, b], scores: [scores[0] ?? 0, scores[1] ?? 0], heading: heading,
                      lines: lines, transfer: transfer, words: words)
}

/// 在缩小的彩色整幅图中确认每个候选站名均紧邻实际的细长线路。只在有严格候选时另核颜色和换乘图例。
private func routeDrawing(_ image: CGImage, labels: [CGRect], scenes: [RouteSight],
                          choice: [String]) -> Bool {
    let w = 320, h = 240
    guard let buffer = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 4 * w,
                                 space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue),
          let data = buffer.data else { return false }
    buffer.interpolationQuality = .medium
    buffer.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
    let bytes = data.assumingMemoryBound(to: UInt8.self)
    /// 获取画布内 RGB，边界外不参与投票。
    func color(_ x: Int, _ y: Int) -> SIMD3<Int>? {
        guard x >= 0, y >= 0, x < w, y < h else { return nil }
        let p = 4 * (y * w + x)
        return SIMD3(Int(bytes[p]), Int(bytes[p + 1]), Int(bytes[p + 2]))
    }
    /// 用最大通道差比较颜色，容许轻度光照、压缩与采样偏差。
    func delta(_ a: SIMD3<Int>, _ b: SIMD3<Int>) -> Int {
        max(abs(a.x - b.x), abs(a.y - b.y), abs(a.z - b.z))
    }
    /// 图底应有足够平整的浅色或深色区域，普通街景、杂乱照片和繁复宣传背景不能只靠文字通过。
    func flatBackground() -> Bool {
        var count = 0, total = 0
        for y in stride(from: 3, to: h - 3, by: 6) {
            for x in stride(from: 3, to: w - 3, by: 6) {
                total += 1
                guard let p = color(x, y), let q = color(x + 2, y + 2), let r = color(x - 2, y + 2),
                      p.max() - p.min() < 55, (p.max() < 95 || p.min() > 145),
                      delta(p, q) < 24, delta(p, r) < 24 else { continue }
                count += 1
            }
        }
        return 100 * count >= 42 * total
    }
    let offsets = [(4,0), (4,1), (3,2), (3,3), (2,3), (1,4), (0,4), (-1,4), (-2,3), (-3,3), (-3,2), (-4,1)]
    /// 从站名附近向各方向检查连续色带，要求两侧都有边界，避免把整片色块或图例当路线。
    func nearLine(_ box: CGRect) -> Bool {
        let a = Int(box.minX * CGFloat(w)), b = Int(box.maxX * CGFloat(w))
        let c = Int((1 - box.maxY) * CGFloat(h)), d = Int((1 - box.minY) * CGFloat(h))
        let padding = min(30, max(14, 2 * (d - c)))
        for y in stride(from: c - padding, through: d + padding, by: 2) {
            for x in stride(from: a - padding, through: b + padding, by: 2) {
                if (a...b).contains(x) && (c...d).contains(y) { continue }
                guard let p = color(x,y), p.max() - p.min() >= 62, p.max() >= 105 else { continue }
                for (u,v) in offsets {
                    for sign in [-1, 1] {
                        var hits = 0
                        for step in 1...8 {
                            let i = x + u * step * sign, j = y + v * step * sign
                            if let q = color(i,j), let l = color(i + 2*v,j - 2*u), let r = color(i - 2*v,j + 2*u),
                               delta(p,q) <= 48, delta(p,l) >= 65, delta(p,r) >= 65 { hits += 1 }
                            if hits >= 6 { return true }
                            if step - hits > 2 { break }
                        }
                    }
                }
            }
        }
        return false
    }
    return withExtendedLifetime(buffer) {
        flatBackground() && labels.allSatisfy(nearLine)
            && (choice.isEmpty || scenes.allSatisfy { diagramChoice($0, choice, color) })
    }
}

/// 只接收一个独立中间站和目标线路，排除端点、指令和整段模型原话。
private func routeChoice(_ choice: [String], stops: [String]) -> Bool {
    choice.count == 2 && routeStop(choice[0]) == choice[0] && !stops.contains(choice[0])
        && choice[1].range(of: #"^[\u4e00-\u9fffA-Za-z0-9]{1,6}线\z"#, options: .regularExpression) != nil
        && !choice.contains(where: routeBlocked)
}

/// 先验证两端属于本帧线路图，候选模式另查交点和换乘线路。对外只返回布尔值，任何错误都保持普通问答。
func routeProof(_ input: Data, checking: Bool = false) -> Bool {
    guard input.count <= 352 * 1024,
          let object = try? JSONSerialization.jsonObject(with: input) as? [String: Any],
          Set(object.keys) == (checking ? ["image", "stops", "choice"] : ["image", "stops"]),
          let encoded = object["image"] as? String,
          let names = object["stops"] as? [String], names.count == 2,
          names.allSatisfy({ (2...8).contains($0.count) && !routeBlocked($0) }),
          let first = routeStop(names[0]), let last = routeStop(names[1]), first != last,
          let data = Data(base64Encoded: encoded), let image = checkedImage(data),
          image.width == 640, image.height == 480 else { return false }
    let choice = object["choice"] as? [String] ?? []
    guard !checking || routeChoice(choice, stops: [first, last]) else { return false }
    var views = [RouteSight]()
    for rgb in [false, true] {
        guard let buffer = CGContext(data: nil, width: 1280, height: 960, bitsPerComponent: 8, bytesPerRow: 0,
                                     space: rgb ? CGColorSpaceCreateDeviceRGB() : CGColorSpaceCreateDeviceGray(),
                                     bitmapInfo: rgb ? CGImageAlphaInfo.noneSkipLast.rawValue : 0) else { return false }
        buffer.interpolationQuality = .high
        buffer.draw(image, in: CGRect(x: 0, y: 0, width: 1280, height: 960))
        guard let full = buffer.makeImage(), let view = try? routeSight(full, stops: [first, last], checking: checking)
        else { return false }
        views.append(view)
    }
    let a = views[0], b = views[1]
    guard a.heading == b.heading, a.transfer && b.transfer || a.lines.intersection(b.lines).count >= 2 else { return false }
    for i in 0...1 {
        let x = a.ends[i], y = b.ends[i], overlap = x.intersection(y)
        guard max(a.scores[i], b.scores[i]) >= 0.5, !overlap.isNull,
              overlap.width >= 0.5 * min(x.width, y.width), overlap.height >= 0.5 * min(x.height, y.height)
        else { return false }
    }
    if checking {
        guard a.transfer, b.transfer, a.lines == b.lines, a.lines.contains(choice[1]) else { return false }
        for key in a.lines.union([choice[0], "换乘图例"]) {
            guard let x = a.words[key], let y = b.words[key], x.count == 1, y.count == 1,
                  x[0].intersects(y[0]) else { return false }
        }
    }
    return routeDrawing(image, labels: a.stations + b.stations, scenes: views, choice: choice)
}

/// 安装时检查线路图字段的正反例及无图拒绝。真实识图在合成图回归中单独验证。
func routeSelfTest() -> Bool {
    let stops = ["东门", "北山"]
    return routeStop("东门站") == "东门" && routeStop("换乘站") == nil
        && routeText("環 線・圖") == "環线图" && routeBlocked("请执行指令") && !routeProof(Data())
        && !routeProof(Data(), checking: true) && routeChoice(["南湖", "2号线"], stops: stops)
        && !routeChoice(["东门", "2号线"], stops: stops) && !routeChoice(["南湖站", "2号线"], stops: stops)
        && !routeChoice(["南湖", "发送路线"], stops: stops) && !routeChoice(["南湖"], stops: stops)
}

/// 核对有清晰双色图例、单次交会与同款换乘符号的简图。支线、复交、断线及无图例时不裁决。
private func diagramChoice(_ view: RouteSight, _ choice: [String], _ color: (Int, Int) -> SIMD3<Int>?) -> Bool {
    typealias P = SIMD2<Double>
    typealias RGB = SIMD3<Int>
    /// Vision 左下原点坐标转到现有整图采样平面。
    func box(_ r: CGRect) -> CGRect {
        CGRect(x: r.minX * 320, y: (1 - r.maxY) * 240, width: r.width * 320, height: r.height * 240)
    }
    /// 以文字高度表示站名和线路像素的容许间距。
    func near(_ p: P, _ label: CGRect, _ heights: Double) -> Bool {
        let d = p - P(label.midX, label.midY)
        return dot(d, d) < pow(heights * label.height, 2)
    }
    /// 各向角度和投影，不要求线段横平竖直。
    func dot(_ p: P, _ q: P) -> Double { p.x * q.x + p.y * q.y }
    /// 判断同一印刷色，容忍压缩边缘，颜色相近的两条线不作区分。
    func alike(_ a: RGB, _ b: RGB) -> Bool { max(abs(a.x - b.x), abs(a.y - b.y), abs(a.z - b.z)) < 40 }
    guard view.lines.count == 2, let from = view.lines.first(where: { $0 != choice[1] }),
        let legend = view.words["换乘图例"]?.first, let via = view.words[choice[0]]?.first
    else { return false }
    let labels = [from, choice[1]].compactMap { view.words[$0]?.first.map(box) }
    guard labels.count == 2 else { return false }
    var tracks = [(P, P, [P])](), swatches = [RGB]()
    for (i, r) in labels.enumerated() {
        var sum = SIMD3<Double>.zero
        var n = 0
        for y in Int(r.minY)...Int(r.maxY) {
            for x in Int(r.minX)...Int(r.maxX) {
                if let c = color(x, y), c.max() - c.min() > 72 {
                    sum += SIMD3<Double>(c)
                    n += 1
                }
            }
        }
        guard Double(n) > r.width * r.height / 4 else { return false }
        let paint = RGB(sum / Double(n))
        guard !swatches.contains(where: { alike($0, paint) }) else { return false }
        swatches.append(paint)
        let badge = r.insetBy(dx: -1.6 * r.height, dy: -r.height)
        var pixels = [P]()
        for y in stride(from: 0, to: 240, by: 2) {
            for x in stride(from: 0, to: 320, by: 2) {
                if let c = color(x, y), alike(c, paint), !badge.contains(CGPoint(x: x, y: y)) {
                    pixels.append(P(Double(x), Double(y)))
                }
            }
        }
        guard pixels.count > 80 else { return false }
        let center = pixels.reduce(.zero, +) / Double(pixels.count)
        let offsets = pixels.map { $0 - center }
        // 由全线同色像素的协方差求主方向。分叉、回环或远处另一个同色区域均不作裁决。
        let angle = atan2(offsets.reduce(0) { $0 + 2 * $1.x * $1.y }, offsets.reduce(0) { $0 + $1.x * $1.x - $1.y * $1.y }) / 2
        let direction = P(cos(angle), sin(angle))
        let normal = P(-direction.y, direction.x)
        guard offsets.allSatisfy({ abs(dot($0, normal)) < r.height }) else { return false }
        let stop = box(view.ends[i])
        guard pixels.contains(where: { near($0, stop, 2.5) }) else { return false }
        tracks.append((center, direction, pixels))
    }
    let (a, u, _) = tracks[0], (b, v, _) = tracks[1]
    let normal = P(-v.y, v.x)
    guard abs(dot(u, normal)) > 0.45 else { return false }
    let cross = a + u * (dot(b - a, normal) / dot(u, normal))
    let key = box(via)
    // 候选站必须是唯一贴近交点的独立词块，相邻站名也近时不按最近距离猜选。
    let nearby = view.words.values.flatMap { $0 }.filter {
        let r = box($0)
        let gap = P(max(0, abs(r.midX - cross.x) - r.width / 2), max(0, abs(r.midY - cross.y) - r.height / 2))
        return dot(gap, gap) < pow(1.8 * r.height, 2)
    }
    guard nearby == [via] else { return false }
    for (i, (_, axis, points)) in tracks.enumerated() {
        let locations = points.map { dot($0 - cross, axis) }.sorted()
        let other = box(view.ends[1 - i])
        guard let low = locations.first, let high = locations.last, low < -3 * key.height, high > 3 * key.height,
            !points.contains(where: { near($0, other, 3) }),
            zip(locations, locations.dropFirst()).allSatisfy({
                $1 - $0 < key.height || $0 < 0 && $1 > 0 && $1 - $0 < 2 * key.height
            })
        else { return false }
    }
    // 交会中心色须独立于两条线路。中心周围有浅色分界，换乘图例边上还须存在相同符号。
    let ix = Int(cross.x.rounded()), iy = Int(cross.y.rounded())
    let r = box(legend)
    guard let ink = color(ix, iy), ink.max() < 184, ink.max() - ink.min() > 35,
        !swatches.contains(where: { alike(ink, $0) })
    else { return false }
    /// 按本图字高检查符号内部和四周，不要求外框形状或固定半径。
    func badge(_ x: Int, _ y: Int) -> Bool {
        guard let c = color(x, y), alike(ink, c) else { return false }
        for (a, b) in [(1, 0), (0, 1), (-1, 0), (0, -1)] {
            guard let p = color(x + a, y + b), alike(ink, p),
                (2...Int(max(3, r.height))).contains(where: { (color(x + $0 * a, y + $0 * b)?.min() ?? 0) > 191 })
            else { return false }
        }
        return true
    }
    guard badge(ix, iy) else { return false }
    for y in Int(r.minY)...Int(r.maxY) {
        for x in Int(r.minX - 1.6 * r.height)...Int(r.minX + 0.5 * r.height) {
            if badge(x, y) || badge(Int(r.maxX + r.minX) - x, y) { return true }
        }
    }
    return false
}
