"""语音工作台的浅色主题、矢量图标和轻量过渡。所有绘制都在 Qt 线程完成。"""

from pathlib import Path

from PySide6.QtCore import QDir, Qt, QRectF, QSize, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QLabel, QPlainTextEdit, QSlider, QWidget


QDir.setSearchPaths("jacIcons", [str(Path(__file__).resolve().with_name("icons"))])

LIGHT_QSS = """
QWidget { color: #1c2842; font-size: 14px; selection-background-color: #dce6ff;
    selection-color: #142c71; }
QMainWindow, QWidget#desk { background: #f4f6fb; }
QDialog, QMenu, QScrollArea, QWidget#page { background: #ffffff; }
QFrame#rail { background: #ffffff; border-right: 1px solid #dfe4ef; }
QFrame#panel { background: #ffffff; border-radius: 18px; border: 1px solid #e1e6ef; }
QLabel { border: none; }
QLabel#brand { color: #192650; font-weight: 700; font-size: 22px; letter-spacing: 1px; }
QLabel#heading { font-weight: 700; font-size: 25px; }
QLabel#sectionTitle { font-size: 17px; font-weight: 600; }
QLabel#modelLabel { color: #354663; font-weight: 600; }
QLabel#hint, QLabel#session { color: #61718b; font-size: 13px; }
QLabel#railTitle { color: #78869e; font-size: 12px; padding: 10px 12px 3px; }
QLabel#separator { background: #e6eaf3; min-height: 1px; max-height: 1px; }
QLabel#statePill { color: #51617a; background: #e5eaf3; padding: 6px 12px;
    border-radius: 13px; font-size: 12px; font-weight: 500; }
QLabel#statePill[active="true"] { background: #d9f6eb; color: #087455; }
QLabel#notice { background: #fff3da; color: #815513; border-radius: 9px; padding: 9px; font-size: 13px; }
QPushButton { color: #253655; background: #ffffff; border: 1px solid #d4dceb;
    padding: 9px 14px; border-radius: 10px; font-weight: 500; }
QPushButton:hover { background: #f1f5ff; border-color: #a8baf7; }
QPushButton:pressed { background: #dfe7ff; }
QPushButton:disabled { color: #8a97b0; background: #eff2f8; border-color: #e3e8f1; }
QPushButton#primary { background: #405ee5; color: #ffffff; border: 1px solid #405ee5;
    padding: 11px 21px; font-weight: 600; }
QPushButton#primary:hover { background: #3452d7; }
QPushButton#primary:pressed { background: #253ead; }
QPushButton#primary[running="true"] { background: #cf4253; border-color: #cf4253; }
QPushButton#primary[running="true"]:hover { background: #bc3047; }
QPushButton#primary:disabled { background: #8496e5; color: #ffffff; border-color: #8496e5; }
QPushButton#backend { padding: 11px 17px; }
QPushButton#railButton { text-align: left; padding: 11px 12px; background: #ffffff;
    border: 0; font-size: 14px; color: #445571; }
QPushButton#railButton:hover { background: #f2f5fb; }
QPushButton#railButton:checked { background: #eaf0ff; color: #304fce; font-weight: 600; }
QPushButton#railButton:pressed { background: #dde6ff; }
QPushButton#railButton:disabled { color: #99a5ba; }
QPushButton#quiet { font-size: 13px; padding: 7px 10px; }
QPushButton#icon { border: none; border-radius: 8px; padding: 6px; }
QPushButton#tab { padding: 8px 10px; border: none; border-radius: 8px; color: #62728c; }
QPushButton#tab:checked { background: #eaf0ff; color: #304fce; font-weight: 600; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QPlainTextEdit:focus { border-color: #7187eb; }
QPlainTextEdit, QListWidget, QTreeWidget { background: #ffffff; border: 1px solid #dae1ef;
    padding: 8px; border-radius: 10px; alternate-background-color: #f5f7fb; }
QHeaderView::section { background: #f4f6fb; color: #4d607e; border: none;
    border-bottom: 1px solid #e3e8f1; padding: 8px; }
QTreeWidget::item, QListWidget::item { padding: 6px; }
QPlainTextEdit#console { border: none; font-size: 16px; padding: 0; }
QPlainTextEdit#diagnostics { background: #f7f9fd; border-color: #e0e6f0; color: #495e7e;
    font-size: 12px; padding: 9px; }
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit { background: #f8faff; border: 1px solid #dbe2ee;
    padding: 7px 9px; min-height: 21px; border-radius: 9px; font-size: 13px; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow, QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url(jacIcons:down.svg); width: 12px; height: 8px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url(jacIcons:up.svg); width: 12px; height: 8px; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    border: none; width: 21px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover, QComboBox::drop-down:hover { background: #e8efff; border-radius: 7px; }
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {
    color: #7887a1; background: #f1f3f7; }
QComboBox QAbstractItemView { color: #253655; background: white; selection-color: #304fce;
    selection-background-color: #eaf0ff; outline: none; }
QCheckBox { spacing: 8px; padding: 5px 0; }
QCheckBox:disabled { color: #8b97ad; }
QProgressBar { border: none; background: #e7edf8; min-height: 6px; max-height: 6px; border-radius: 3px; }
QProgressBar::chunk { background: #3eb794; border-radius: 3px; }
QScrollArea { border: none; }
QScrollBar:vertical { background: #ffffff; width: 7px; margin: 0; }
QScrollBar::handle:vertical { background: #c6d1e3; border-radius: 3px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: #ffffff; }
QSplitter::handle { background: #f4f6fb; }
QSplitter::handle:hover { background: #e5ebfa; }
QToolTip { background: #ffffff; color: #253655; border: 1px solid #dae1ef; padding: 6px; }
"""

_PATHS = {
    "voice": "M3 10v4 M7.5 6v12 M12 3v18 M16.5 7v10 M21 10v4",
    "mic": "M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z M5 11v1a7 7 0 0 0 14 0v-1 M12 19v3",
    "stop": "M6 5h12q1 0 1 1v12q0 1-1 1H6q-1 0-1-1V6q0-1 1-1Z",
    "memory": "M3 5q5-2 9 1 4-3 9-1v14q-5-2-9 1-4-3-9-1Z M12 6v14",
    "task": "M7 5H5q-2 0-2 2v12q0 2 2 2h14q2 0 2-2V7q0-2-2-2h-2 M8 3h8v4H8z M8 14l3 3 5-6",
    "new": "M13 4H5q-2 0-2 2v13q0 2 2 2h13q2 0 2-2v-8 M10 14l1-4 8-8 3 3-8 8Z",
    "file": "M6 2h8l5 5v15H5V2Z M14 2v6h5 M9 12h6 M9 16h5",
    "folder": "M3 6q0-2 2-2h5l3 3h6q2 0 2 2v9q0 2-2 2H5q-2 0-2-2Z M3 10h18",
    "settings": "M3 7h4m5 0h9 M3 17h9m5 0h4 M7 7a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0 M12 17a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0",
    "logs": "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M7 9l3 3-3 3 M13 15h4",
    "backend": "M5 4h14q2 0 2 2v3q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M5 13h14q2 0 2 2v3q0 2-2 2H5q-2 0-2-2v-3q0-2 2-2 M7 7.5h1 M7 16.5h1",
    "camera": "M4 7h3l2-3h6l2 3h3q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V9q0-2 2-2Z M8 13a4 4 0 1 0 8 0 4 4 0 1 0-8 0",
    "chat": "M5 4h14q2 0 2 2v10q0 2-2 2H10l-6 4v-4q-1 0-1-2V6q0-2 2-2 M8 9h8 M8 13h5",
    "refresh": "M20 10a8 8 0 0 0-14-3L4 9m0-5v5h5 M4 14a8 8 0 0 0 14 3l2-2m0 5v-5h-5",
    "close": "M6 6l12 12 M6 18L18 6",
    "clear": "M4 6h16 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7",
    "lock": "M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2 M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
}


def glyph(name, size=20, color="#617294", tile=None):
    """将内置线描图标绘制为高分辨率像素图，避免平台图标字体和网络依赖。"""
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    area = QRectF(0, 0, size, size)
    if tile:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(tile))
        painter.drawRoundedRect(area, size * .3, size * .3)
        pad = size * .2
        area.adjust(pad, pad, -pad, -pad)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{_PATHS[name]}" '
           f'stroke="{color}" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    QSvgRenderer(svg.encode("utf-8")).render(painter, area)
    painter.end()
    return pix


def set_icon(button, name, *, white=False):
    """让按钮在默认、选中、高亮及禁用状态保持相同的图标尺寸。"""
    icon = QIcon(glyph(name, color="#ffffff" if white else "#5c6e8f"))
    icon.addPixmap(glyph(name, color="#405ee5"), QIcon.Normal, QIcon.On)
    button.setIcon(icon)
    button.setIconSize(QSize(18, 18))
    button.setCursor(Qt.PointingHandCursor)


def panel():
    """白底不透明面板用细描边划分功能区域。"""
    frame = QFrame()
    frame.setObjectName("panel")
    return frame


class ModelSlider(QSlider):
    """带文字的分档滑块。拖动时仅预览，松手才发出一次模型选择变更。"""

    def __init__(self, title, choices, segment_width):
        """将稳定模型标识与可读标签分开，保留原生键盘和无障碍滑块操作。"""
        super().__init__(Qt.Horizontal)
        self.keys, self.labels = tuple(choices), tuple(choices.values())
        self.segment_width = segment_width
        self.position = 0.0
        self.setRange(0, len(choices) - 1)
        self.setPageStep(1)
        self.title = title
        self.setContextMenuPolicy(Qt.ActionsContextMenu)
        self.model_actions = []
        for index, label in enumerate(self.labels):
            choice = self.addAction(f"{index + 1} · {label}")
            choice.triggered.connect(lambda checked=False, key=index: self._choose(key))
            self.model_actions.append(choice)
        self.setAccessibleDescription("聚焦后按数字键直达。" + "，".join(a.text() for a in self.model_actions))
        self._describe(self.value())
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(segment_width * len(choices) + 8, 40)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(155)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self._move_thumb)
        self.valueChanged.connect(self._snap)

    def currentData(self):
        """只返回已提交的选项，拖动经过中间档时不触发授权。"""
        return self.keys[self.value()]

    def _describe(self, index):
        """读屏直接播出当前档位，不要求用户从滑块的数值推断型号。"""
        self.setAccessibleName(f"{self.title}，当前{self.labels[index]}")
        for i, action in enumerate(self.model_actions):
            action.setText(f"{i + 1} · {self.labels[i]}" + ("（当前）" if i == index else ""))
            action.setEnabled(i != index)

    def _choose(self, index):
        """数字键与菜单走现有选择和云端授权，禁用期间不能借菜单绕开。"""
        if self.isEnabled() and index != self.value():
            self.setValue(index)

    def keyPressEvent(self, event):
        """只处理无组合键的直达数字，连续按住不重复发起确认。"""
        index = event.key() - Qt.Key_1
        if event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier) and 0 <= index < len(self.keys):
            if not event.isAutoRepeat():
                self._choose(index)
            event.accept()
            return
        super().keyPressEvent(event)

    def _move_thumb(self, position):
        """刷新滑块的连续位置，避免在绘制期间改变模型。"""
        self.position = position
        self.update()

    def _snap(self, index):
        """从当前连续位置平滑吸附至选中档位。"""
        self._describe(index)
        self.animation.stop()
        if not self.isVisible():
            self._move_thumb(float(index))
            return
        self.animation.setStartValue(self.position)
        self.animation.setEndValue(float(index))
        self.animation.start()

    def _position(self, event):
        """将鼠标横坐标约束于首尾两个档位的中心。"""
        return max(0.0, min(float(self.maximum()), (event.position().x() - 4) / self.segment_width - .5))

    def mousePressEvent(self, event):
        """按下后接管拖动，禁用原生滑槽的连续翻页。"""
        if event.button() == Qt.LeftButton:
            self.animation.stop()
            self.setSliderDown(True)

    def mouseMoveEvent(self, event):
        """指针跨越多个选项时，色块连续跟随。"""
        if self.isSliderDown():
            self._move_thumb(self._position(event))

    def mouseReleaseEvent(self, event):
        """点击或拖放均取最近档位，释放后才允许弹出确认框。"""
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            target = int(self._position(event) + .5)
            if target == self.value():
                self._snap(target)
            else:
                self.setValue(target)

    def wheelEvent(self, event):
        """滚动工作区时不误切换计费模型。"""
        event.ignore()

    def paintEvent(self, event):
        """分别绘制底轨和滑块内文字，拖动到任意位置时仍保持对比度。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        active = self.isEnabled()
        painter.setPen(QPen(QColor("#7890ef" if self.hasFocus() else "#d9e0ee"), 1))
        painter.setBrush(QColor("#e8edf6" if active else "#edf0f6"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 20, 20)
        font = self.font()
        font.setPixelSize(13)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        width = self.segment_width
        thumb = QPainterPath()
        thumb.addRoundedRect(QRectF(4 + width * self.position, 4, width, 32), 16, 16)
        for selected in (False, True):
            if selected:
                painter.fillPath(thumb, QColor("#405ee5" if active else "#8293c5"))
                painter.setClipPath(thumb)
            painter.setPen(QColor("#ffffff" if selected else "#4c6080" if active else "#76869d"))
            for index, label in enumerate(self.labels):
                painter.drawText(QRectF(4 + index * width, 4, width, 32), Qt.AlignCenter, label)
        painter.end()


class Reveal(QWidget):
    """沿单轴展开或收起，固定内容尺寸避免缩放过程中反复换行。"""

    def __init__(self, content, extent, *, horizontal=False, gap=14):
        """默认折叠，使用单个可反向的动画，连续点击从当前进度接续。"""
        super().__init__()
        self.content, self.horizontal = content, horizontal
        self.gap, self.extent = gap, extent
        self.content.setParent(self)
        self.transition = QVariantAnimation(self)
        self.transition.setDuration(230)
        self.transition.setEasingCurve(QEasingCurve.OutCubic)
        self.transition.valueChanged.connect(self._resize)
        self.transition.finished.connect(self._finish)
        self._resize(0)
        self.hide()

    def _resize(self, value):
        """只更新抽屉占用的布局空间，不复制画面或抓取窗口。"""
        if self.horizontal:
            self.setFixedWidth(value)
        else:
            self.setFixedHeight(value)

    def resizeEvent(self, event):
        """沿固定的边缘渐次露出面板，不改变面板内部的控件尺寸。"""
        if self.horizontal:
            self.content.setGeometry(self.gap, 0, self.extent, self.height())
        else:
            self.content.setGeometry(0, self.gap, self.width(), self.extent)
        super().resizeEvent(event)

    def expand(self, visible):
        """从当前尺寸过渡到目标尺寸，收起后让隐藏控件退出键盘焦点链。"""
        self.transition.stop()
        start = self.width() if self.horizontal else self.height()
        end = self.extent + self.gap if visible else 0
        self.setVisible(bool(start or end))
        self.transition.setStartValue(start)
        self.transition.setEndValue(end)
        self.transition.start()

    def _finish(self):
        """隐藏已完全收回的面板。"""
        if not self.transition.endValue():
            self.hide()


class RoundedVideoLabel(QLabel):
    """摄像头只在原比例区域绘制，空闲时使用浅色取景框。"""

    def __init__(self):
        """缓存静态图标，避免空闲状态重复解析图形。"""
        super().__init__()
        self.camera = glyph("camera", 54, "#6981d1", "#ffffff")
        self.setAlignment(Qt.AlignCenter)

    def paintEvent(self, event):
        """直接绘制完整 pixmap，空画面覆盖旧像素，不缓存用户图像。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 13, 13)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(), QColor("#eef3fc"))
        pix = self.pixmap()
        if pix is not None and not pix.isNull():
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(self.rect(), pix)
            return
        x, y = self.width() // 2, self.height() // 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#dfe9fb"))
        painter.drawEllipse(x - 47, y - 69, 94, 94)
        painter.drawPixmap(x - 27, y - 49, self.camera)
        painter.setPen(QColor("#526589"))
        painter.drawText(0, y + 43, self.width(), 24, Qt.AlignCenter, self.text() or "摄像头已暂停")


class ConversationLog(QPlainTextEdit):
    """保持纯文本选择和复制，只有空白时展示对话起始提示。"""

    def __init__(self):
        """在本机预绘制静态音波，不运行空转计时器。"""
        super().__init__()
        self.wave = glyph("voice", 64, "#4967df", "#edf2ff")
        self.hint = "启动语音，说一句「你在吗？」"

    def resizeEvent(self, event):
        """收放设置和日志时保留最新一句，正在翻看历史则不抢滚动位置。"""
        bar = self.verticalScrollBar()
        pinned = bar.value() == bar.maximum()
        super().resizeEvent(event)
        if pinned:
            bar.setValue(bar.maximum())

    def paintEvent(self, event):
        """对话一旦产生内容，编辑器完全接管绘制，不再保留空白页。"""
        super().paintEvent(event)
        if not self.document().isEmpty() or self.height() < 130:
            return
        painter = QPainter(self.viewport())
        width, y = self.viewport().width(), self.viewport().height() // 2
        painter.drawPixmap(width // 2 - 32, y - 78, self.wave)
        font = painter.font()
        font.setWeight(font.Weight.DemiBold)
        font.setPixelSize(20)
        painter.setFont(font)
        painter.setPen(QColor("#233357"))
        painter.drawText(0, y + 4, width, 30, Qt.AlignCenter, "你好，boss")
        font.setPixelSize(13)
        font.setWeight(font.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor("#647594"))
        painter.drawText(0, y + 41, width, 26, Qt.AlignCenter, self.hint)
