"""按 macOS 公共 IOKit 契约核实内置整盘，仅返回总字节数。"""

import ctypes as c
import sys
from contextlib import ExitStack

from .phone_device import _function, _PTR, _UINT


class _Storage:
    """只沿 IOService 直属块设备、块驱动和介质关系取值，不打开磁盘或枚举属性。"""

    def __init__(self, stack):
        """以一次请求为生命周期管理 CF 和 IOKit 对象，离开请求即释放。"""
        self.stack = stack
        self.io = c.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        self.cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.release = _function(self.cf, "CFRelease", None, _PTR)
        self.release_io = _function(self.io, "IOObjectRelease", c.c_int, _UINT)
        self.strings = {}

    def text(self, constant):
        """只用 SDK 的固定键与枚举构造 CFString，从不把系统字符串转出。"""
        if constant not in self.strings:
            create = _function(self.cf, "CFStringCreateWithCString", _PTR, _PTR, c.c_char_p, _UINT)
            key = create(None, constant, 0x08000100)
            if not key:
                raise ValueError
            self.stack.callback(self.release, key)
            self.strings[constant] = key
        return self.strings[constant]

    def entries(self, parent, kind):
        """只匹配注册块设备或指定类型的直接子项。枚举失效、异常或超量时放弃整次读数。"""
        iterator = _UINT()
        if parent is None:
            get = _function(self.io, "IOServiceGetMatchingServices", c.c_int, _UINT, _PTR, _PTR)
            match = _function(self.io, "IOServiceMatching", _PTR, c.c_char_p)(kind)
            if not match or get(0, match, c.byref(iterator)):
                raise ValueError  # get 消耗 match 引用，即使匹配失败也不再释放。
        else:
            get = _function(self.io, "IORegistryEntryGetChildIterator", c.c_int, _UINT, c.c_char_p, _PTR)
            if get(parent, b"IOService", c.byref(iterator)):
                raise ValueError
        if not iterator.value:
            return []
        self.stack.callback(self.release_io, iterator.value)
        step = _function(self.io, "IOIteratorNext", _UINT, _UINT)
        conforms = _function(self.io, "IOObjectConformsTo", _UINT, _UINT, c.c_char_p)
        children = []
        for _ in range(32):
            obj = step(iterator)
            if not obj:
                if not _function(self.io, "IOIteratorIsValid", _UINT, _UINT)(iterator):
                    raise ValueError
                return children
            self.stack.callback(self.release_io, obj)
            if conforms(obj, kind):
                children.append(obj)
        raise ValueError

    def attribute(self, obj, key, kind):
        """仅取一个声明过类型的属性，缺失不能当作零或关闭。"""
        read = _function(self.io, "IORegistryEntryCreateCFProperty", _PTR, _UINT, _PTR, _PTR, _UINT)
        value = read(obj, self.text(key), None, 0)
        if not value:
            raise ValueError
        self.stack.callback(self.release, value)
        if _function(self.cf, "CFGetTypeID", c.c_ulong, _PTR)(value) != _function(self.cf, kind, c.c_ulong)():
            raise ValueError
        return value

    def internal(self, obj):
        """按 IOStorageProtocolCharacteristics.h 在原字典内核对物理连接及位置两个枚举。"""
        protocol = self.attribute(obj, b"Protocol Characteristics", "CFDictionaryGetTypeID")
        get = _function(self.cf, "CFDictionaryGetValue", _PTR, _PTR, _PTR)
        same = _function(self.cf, "CFEqual", c.c_bool, _PTR, _PTR)
        bus = get(protocol, self.text(b"Physical Interconnect"))
        here = get(protocol, self.text(b"Physical Interconnect Location"))
        # 内置读卡器在总线上也可能标作 Internal，不能把其中的存储卡计入机器的内置硬盘。
        if bus and any(same(bus, self.text(label)) for label in (b"Virtual Interface", b"Secure Digital")):
            return False
        if here and any(same(here, self.text(label)) for label in (b"External", b"File", b"RAM")):
            return False
        if not here or not same(here, self.text(b"Internal")):
            raise ValueError
        allowed = (b"Apple Fabric", b"PCI-Express", b"PCI", b"SATA", b"ATA")
        if not bus or not any(same(bus, self.text(label)) for label in allowed):
            raise ValueError
        return True

    def flag(self, obj, key):
        """整盘、可移除和可弹出须分别有明确的 CFBoolean 值。"""
        value = self.attribute(obj, key, "CFBooleanGetTypeID")
        return _function(self.cf, "CFBooleanGetValue", c.c_bool, _PTR)(value)

    def size(self, obj):
        """只读已核实介质的整数 Size，拒绝浮点、溢出或已从设备树移除的读数。"""
        value = self.attribute(obj, b"Size", "CFNumberGetTypeID")
        if _function(self.cf, "CFNumberIsFloatType", c.c_bool, _PTR)(value):
            raise ValueError
        amount = c.c_int64()
        get = _function(self.cf, "CFNumberGetValue", c.c_bool, _PTR, c.c_long, _PTR)
        if not get(value, 4, c.byref(amount)):  # kCFNumberSInt64Type
            raise ValueError
        if not _function(self.io, "IORegistryEntryInPlane", _UINT, _UINT, c.c_char_p)(obj, b"IOService"):
            raise ValueError
        return amount.value


def internal_capacity():
    """须唯一确认一块内置物理整盘。多盘及多路径无法匿名排重，不能报合计。"""
    if sys.platform != "darwin":
        return None
    try:
        with ExitStack() as stack:
            storage = _Storage(stack)
            devices = storage.entries(None, b"IOBlockStorageDevice")
            device, = [item for item in devices if storage.internal(item)]
            driver, = storage.entries(device, b"IOBlockStorageDriver")
            media, = storage.entries(driver, b"IOMedia")
            if (storage.flag(media, b"Whole") is not True or storage.flag(media, b"Removable") is not False
                    or storage.flag(media, b"Ejectable") is not False):
                return None
            amount = storage.size(media)
            if type(amount) is int and 0 < amount < 2**63 and amount % 512 == 0:
                return amount
    except (OSError, AttributeError, ValueError, OverflowError, c.ArgumentError):
        pass
    return None
