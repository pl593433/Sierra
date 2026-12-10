"""Camera intent routing, local observations, and frame encoding."""
import re
from functools import lru_cache
from math import dist


SHARE_HELP = (
    "Turn on the dashboard camera and ask what is visible, or type "
    "'/camera share <your question>' in Command Input. Sierra sends one frame to Gemini."
)


def camera_intent(text):
    text = text.strip().casefold()
    if re.fullmatch(r"/camera share [^\r\n]{1,600}", text):
        return "share"
    if text == "/camera analyze":
        return "detailed"
    if re.search(r"\b(?:screen|desktop|display|monitor)\b|स्क्रीन|डेस्कटॉप", text) and not re.search(
        r"\b(?:camera|webcam)\b|कैमरा|कैमरे", text
    ):
        return None
    if (re.search(r"\b(?:finger[s]?|fingr[s]?|ungli(?:yaan|yan|ya|yā̃)?|anguli|thumb|haath|hath|hand)\b"
                  r"|उ[ंँ]गलि(?:यां|याँ|य[ोोंँ]+)|उ[ंँ]गली|अंगूठ|हाथ", text)
            and re.search(r"\b(?:count|how many|see|showing|holding up|raised|kitn\w*|gin\w*|"
                          r"dikh\w*|dekh\w*|camera)\b|कितन|गिन|दिख|देख|कैमर", text)):
        return "hand"
    visual = re.search(r"\b(?:camera|webcam|this (?:object|product|component|diagram|document)|"
                       r"(?:ye|is|jo) (?:object|product|component|diagram|document))\b", text)
    if visual and re.search(
        r"\b(?:analy[sz]e|examine|identify|inspect|explain|read|detail(?:ed|s)?|pehchano|padho)\b", text
    ):
        return "detailed"
    if re.search(r"कैमर[ाे].*(?:विस्तार|जानकारी|पहचान)", text):
        return "detailed"
    if re.search(r"\b(?:how do i look|what (?:can|do) you see|mere saamne kya|"
                 r"kya dikh(?:ta|ti)? (?:raha|rahi|hai)|kya dekh pa rahi)\b"
                 r"|क्या\s+(?:दिख|देख)|मेरे सामने क्या", text):
        return "casual"
    if re.search(r"\b(?:this|my|the|mera|ye) (?:wall|room|outfit|setup)\b", text) and re.search(
        r"\b(?:look|colour|color|paint|decorat\w*|lighting|dikh\w*|kaisa|kaisi|rang)\b", text
    ):
        return "casual"
    if re.search(r"\b(?:camera|camra|kamera|webcam|shirt|outfit|room|wall)\b", text) and re.search(
        r"\b(?:see|look|colour|color|lighting|dikh\w*|kaisa|kaisi|rang|lag raha)\b", text
    ):
        return "casual"
    if visual and re.search(r"\b(?:yeh? kya|what is this|kaunsi cheez|saamne kya|samne kya)\b", text):
        return "casual"
    if re.search(r"कैमर[ाे].*(?:दिख|देख|क्या|चीज़)|(?:शर्ट|कमरे|दीवार).*(?:रंग|रोशनी)", text):
        return "casual"
    return None


def local_observation(frame):
    import cv2
    import numpy as np

    hsv = cv2.cvtColor(cv2.resize(frame, (64, 48)), cv2.COLOR_BGR2HSV)
    hue, saturation, value = (hsv[:, :, channel] for channel in range(3))
    light = float(np.median(value))
    brightness = "dim" if light < 70 else "bright" if light > 180 else "moderately lit"
    # Report a broad color only when it dominates the sampled image.
    names = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink")
    bins = np.digitize(hue, (10, 22, 34, 78, 102, 132, 157, 170)) % len(names)
    counts = np.bincount(bins[(saturation > 65) & (value > 55)], minlength=len(names))
    colors = [names[i] for i in np.argsort(counts)[::-1][:3] if counts[i] > hue.size * 0.12]
    observations = []
    try:
        hand = hand_observation(frame, only_if_detected=True)
        if hand:
            observations.append(hand)
    except Exception:
        pass  # Scene and lighting analysis still apply if hand detection is unavailable.
    try:
        height, width = frame.shape[:2]
        scale = min(1, 640 / max(height, width))
        sample = cv2.resize(frame, (int(width * scale), int(height * scale))) if scale < 1 else frame
        ok, jpeg = cv2.imencode(".jpg", sample)
        if ok:
            observations.extend(_local_labels(jpeg.tobytes()))
    except Exception:
        observations.append("Local object and scene classification was unavailable.")
    observations.append(f"The overall image looks {brightness}.")
    if colors:
        observations.append("Prominent frame colors: " + ", ".join(colors) + ".")
    edge_light = [float(np.median(value[:, :32])), float(np.median(value[:, 32:]))]
    if abs(edge_light[0] - edge_light[1]) > 40:
        observations.append(f"The {'left' if edge_light[0] > edge_light[1] else 'right'} half is brighter.")
    return " ".join(observations)


def _likely_category(results):
    if results is None or len(results) == 0:
        return None
    best = results[0]
    confidence = best.confidence()
    runner_up = results[1].confidence() if len(results) > 1 else 0.0
    if confidence >= 0.65 or (confidence >= 0.45 and confidence - runner_up >= 0.10):
        return str(best.identifier()).replace("_", " ")
    return None


_DIGITS = {
    "thumb": ("ThumbCMC", "ThumbMP", "ThumbIP", "ThumbTip"),
    **{name.lower(): tuple(name + joint for joint in ("MCP", "PIP", "DIP", "Tip"))
       for name in ("Index", "Middle", "Ring", "Little")},
}


def _raised_fingers(points):
    """Recognize clear front-facing poses. Return None for uncertain digits."""
    wrist = points.get("Wrist")
    index = points.get("IndexMCP")
    little = points.get("LittleMCP")
    if wrist is None or index is None or little is None:
        return None
    palm_width = dist(index, little)
    if palm_width < 0.045:
        return None

    raised = []
    for digit, joints in _DIGITS.items():
        if any(name not in points for name in joints):
            return None
        base, middle, distal, tip = (points[name] for name in joints)
        length = dist(base, middle) + dist(middle, distal) + dist(distal, tip)
        if length < palm_width * 0.20:
            return None
        extension = dist(base, tip) / length
        if digit == "thumb":
            # A thumb folded across the palm may be straight. Require it to
            # extend beyond the index side of the palm in the image.
            outside = sum((index[i] - tip[i]) * (little[i] - index[i]) for i in (0, 1)) / palm_width**2
            if extension >= 0.87 and outside >= 0.26:
                raised.append(digit)
            elif extension > 0.73 and outside > 0.10:
                return None
        else:
            reach = (dist(wrist, tip) - dist(wrist, middle)) / palm_width
            if extension >= 0.90 and reach >= 0.18:
                raised.append(digit)
            elif extension > 0.78 and reach > 0.05:
                return None
    return raised


@lru_cache(maxsize=1)
def _hand_vision_symbols():
    import ctypes
    import objc

    framework, (handler_class, *_) = _vision_classes()
    objc.registerMetaDataForSelector(
        b"VNHumanHandPoseObservation", b"recognizedPointsForJointsGroupName:error:",
        {"arguments": {3: {"type_modifier": b"o"}}},
    )

    def constant(name):
        address = ctypes.c_void_p.in_dll(framework, name)
        return objc.objc_object(c_void_p=address)

    names = ("Wrist", *(joint for joints in _DIGITS.values() for joint in joints))
    keys = {name: constant("VNHumanHandPoseObservationJointName" + name) for name in names}
    return handler_class, objc.lookUpClass("VNDetectHumanHandPoseRequest"), keys, constant(
        "VNHumanHandPoseObservationJointsGroupNameAll",
    )


def hand_observation(frame, *, only_if_detected=False):
    import cv2
    import objc
    from Foundation import NSArray, NSData, NSDictionary

    handler_class, request_class, keys, all_joints = _hand_vision_symbols()
    height, width = frame.shape[:2]
    scale = min(1, 960 / max(height, width))
    sample = cv2.resize(frame, (int(width * scale), int(height * scale))) if scale < 1 else frame
    ok, encoded = cv2.imencode(".jpg", sample)
    if not ok:
        return None if only_if_detected else "The camera frame could not be prepared for finger counting."
    jpeg = encoded.tobytes()
    with objc.autorelease_pool():
        request = request_class.alloc().init()
        request.setMaximumHandCount_(2)
        data = NSData.dataWithBytes_length_(jpeg, len(jpeg))
        handler = handler_class.alloc().initWithData_options_(data, NSDictionary.dictionary())
        ok, error = handler.performRequests_error_(NSArray.arrayWithObject_(request), None)
        if not ok or error is not None or request.results() is None:
            return None if only_if_detected else "Local finger detection is currently unavailable."
        hands = request.results()
        if len(hands) != 1:
            return None if only_if_detected else (
                "I can't count the fingers reliably. Hold one hand in the center, palm toward the camera."
            )
        landmarks, error = hands[0].recognizedPointsForJointsGroupName_error_(all_joints, None)
        if landmarks is None or error is not None:
            return "I couldn't resolve the finger joints clearly."
        points = {}
        for name, key in keys.items():
            point = landmarks.objectForKey_(key)
            if point is not None and point.confidence() >= 0.55:
                position = point.location()
                points[name] = (position.x * width / max(width, height),
                                position.y * height / max(width, height))
    raised = _raised_fingers(points)
    if raised is None:
        return "One hand appears in frame, but the count is unclear. Keep the wrist and all five fingertips visible."
    names = ", ".join(raised) if raised else "none"
    return f"Estimated raised digits on the visible hand: {len(raised)} ({names}, including the thumb if raised)."


def _local_labels(jpeg):
    import objc
    from Foundation import NSArray, NSData, NSDictionary

    _, (handler_class, face_class, people_class) = _vision_classes()
    with objc.autorelease_pool():
        handler = handler_class.alloc().initWithData_options_(
            NSData.dataWithBytes_length_(jpeg, len(jpeg)), NSDictionary.dictionary(),
        )

        def run(request):
            try:
                ok, error = handler.performRequests_error_(NSArray.arrayWithObject_(request), None)
                return request.results() if ok and error is None else None
            except Exception:
                return None

        labels = []
        people = run(people_class.alloc().init())
        if people is not None and any(person.confidence() >= 0.75 for person in people):
            labels.append("A person appears in the frame.")
        else:
            faces = run(face_class.alloc().init())
            if faces is not None and any(face.confidence() >= 0.8 for face in faces):
                labels.append("A face appears in the frame.")

        classifier_class = objc.lookUpClass("VNClassifyImageRequest")
        centered = classifier_class.alloc().init()
        centered.setRegionOfInterest_(((0.20, 0.20), (0.60, 0.60)))
        center_results = run(centered)
        full_results = run(classifier_class.alloc().init())
        center_label = _likely_category(center_results)
        full_label = _likely_category(full_results)
        if center_label:
            labels.append(f"The center of the frame may contain: {center_label}.")
        if full_label and full_label != center_label:
            labels.append(f"Possible whole-frame category: {full_label}.")
        if center_results is None and full_results is None:
            labels.append("Local object and scene classification was unavailable.")
        elif not (center_label or full_label):
            labels.append("The local classifier could not identify a clear object or scene.")
        return labels


@lru_cache(maxsize=1)
def _vision_classes():
    import ctypes
    import objc

    framework = ctypes.CDLL("/System/Library/Frameworks/Vision.framework/Vision")
    objc.registerMetaDataForSelector(
        b"VNImageRequestHandler", b"performRequests:error:",
        {"arguments": {3: {"type_modifier": b"o"}}},
    )
    names = ("VNImageRequestHandler", "VNDetectFaceRectanglesRequest", "VNDetectHumanRectanglesRequest")
    return framework, tuple(objc.lookUpClass(name) for name in names)


def encode_camera_frame(frame):
    """Encode the whole frame in memory, keeping the preview's framing."""
    import cv2

    height, width = frame.shape[:2]
    scale = min(1.0, 1920 / max(height, width))
    if scale < 1:
        frame = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))),
                           interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("The camera image could not be encoded.")
    return encoded.tobytes()
