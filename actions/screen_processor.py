"""Desktop screenshots for Sierra's existing screen-vision path."""
from __future__ import annotations

import io
import os
import sys
import threading
from functools import lru_cache
from core.screen_privacy import access

try:
    import mss
    import mss.tools
    _MSS = True
except ImportError:
    _MSS = False

try:
    import PIL.Image
    _PIL = True
except ImportError:
    _PIL = False


_IMG_MAX_W = 1280
_IMG_MAX_H = 720
_JPEG_Q    = 82


class PreviewProtectionError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _screen_capture_classes():
    import ctypes
    import objc

    framework = ctypes.CDLL("/System/Library/Frameworks/ScreenCaptureKit.framework/ScreenCaptureKit")
    for name, selector, index, result_type in (
        (b"SCShareableContent", b"getShareableContentWithCompletionHandler:", 2, b"@"),
        (b"SCScreenshotManager", b"captureImageWithFilter:configuration:completionHandler:", 4, b"^{CGImage=}"),
    ):
        objc.registerMetaDataForSelector(name, selector, {"arguments": {index: {"callable": {
            "retval": {"type": b"v"},
            "arguments": {0: {"type": b"^v"}, 1: {"type": result_type}, 2: {"type": b"@"}},
        }}}})
    names = ("SCShareableContent", "SCContentFilter", "SCStreamConfiguration", "SCScreenshotManager")
    return framework, tuple(objc.lookUpClass(name) for name in names)


def _await_mac_capture(register):
    done = threading.Event()
    result = []

    def complete(value, error):
        result.append((value, error))
        done.set()

    register(complete)
    if not done.wait(4) or result[0][0] is None or result[0][1] is not None:
        raise PreviewProtectionError("macOS application exclusion did not complete.")
    return result[0][0]


def _mac_grab_without_sierra(bounds):
    import Quartz as q
    from Foundation import NSArray, NSMutableData

    if not q.CGPreflightScreenCaptureAccess():
        raise PreviewProtectionError("Screen capture permission is unavailable.")
    _, (content_class, filter_class, config_class, screenshot_class) = _screen_capture_classes()
    content = _await_mac_capture(content_class.getShareableContentWithCompletionHandler_)
    own_application = next((app for app in content.applications() if app.processID() == os.getpid()), None)
    display_id = q.CGMainDisplayID()
    if bounds is not None:
        display_id = None
        for candidate in content.displays():
            rect = q.CGDisplayBounds(candidate.displayID())
            if (*rect.origin, *rect.size) == bounds:
                display_id = candidate.displayID()
                break
    display = next((item for item in content.displays() if item.displayID() == display_id), None)
    if own_application is None or display is None:
        raise PreviewProtectionError("Could not identify the Sierra application and target display.")
    capture_filter = filter_class.alloc().initWithDisplay_excludingApplications_exceptingWindows_(
        display, NSArray.arrayWithObject_(own_application), NSArray.array(),
    )
    if capture_filter is None:
        raise PreviewProtectionError("macOS could not construct the Sierra exclusion filter.")
    config = config_class.alloc().init()
    config.setWidth_(q.CGDisplayPixelsWide(display_id))
    config.setHeight_(q.CGDisplayPixelsHigh(display_id))
    image = _await_mac_capture(
        lambda callback: screenshot_class.captureImageWithFilter_configuration_completionHandler_(
            capture_filter, config, callback,
        ),
    )
    data = NSMutableData.data()
    destination = q.CGImageDestinationCreateWithData(data, "public.png", 1, None)
    if destination is None:
        raise PreviewProtectionError("Could not allocate the protected screenshot encoder.")
    q.CGImageDestinationAddImage(destination, image, None)
    if not q.CGImageDestinationFinalize(destination):
        raise PreviewProtectionError("Could not encode the protected screenshot.")
    with PIL.Image.open(io.BytesIO(bytes(data))) as decoded:
        return decoded.convert("RGB")


def desktop_grab(grab, bounds=None, *, ticket=None):
    """Protect any desktop capture that could contain the local camera preview."""
    from core.camera_service import camera_service

    if ticket is None:
        ticket = access.ticket()
    access.require(ticket)
    generation, protected = camera_service.screenshot_state()
    if protected:
        try:
            if sys.platform != "darwin":
                raise PreviewProtectionError("Window exclusion is unavailable.")
            image = _mac_grab_without_sierra(bounds)
        except Exception:
            raise PreviewProtectionError(
                "Screenshot paused: Sierra could not exclude its camera preview. Turn the camera off to capture the desktop."
            ) from None
    else:
        image = grab()
    access.require(ticket)
    if not protected and camera_service.screenshot_state()[0] != generation:
        raise PreviewProtectionError("Screenshot discarded because camera preview state changed during capture.")
    return image


def _compress(img_bytes: bytes, source_format: str = "PNG") -> tuple[bytes, str]:
    if not _PIL:
        return img_bytes, f"image/{source_format.lower()}"

    try:
        img = PIL.Image.open(io.BytesIO(img_bytes)).convert("RGB")
        img.thumbnail((_IMG_MAX_W, _IMG_MAX_H), PIL.Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=_JPEG_Q, optimize=False)
        return buf.getvalue(), "image/jpeg"
    except Exception as e:
        print(f"[Vision] ⚠️  Image compress failed: {e}")
        return img_bytes, f"image/{source_format.lower()}"


def _capture_screen(ticket) -> tuple[bytes, str]:
    access.require(ticket)
    if not _MSS:
        raise RuntimeError("mss is not installed. Run: pip install mss")

    with mss.mss() as sct:
        monitors = sct.monitors          # [0] = all combined, [1..n] = real screens
        target   = monitors[1] if len(monitors) > 1 else monitors[0]
        bounds = tuple(target[key] for key in ("left", "top", "width", "height"))

        def capture():
            shot = sct.grab(target)
            return mss.tools.to_png(shot.rgb, shot.size)

        png = desktop_grab(capture, bounds, ticket=ticket)
        if not isinstance(png, bytes):
            buf = io.BytesIO()
            png.save(buf, format="PNG")
            png = buf.getvalue()

    access.require(ticket)
    return _compress(png, "PNG")


