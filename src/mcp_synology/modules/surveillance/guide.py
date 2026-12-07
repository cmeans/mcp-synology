"""What Synology's Surveillance Station Web API guide says each reply field is (#811).

Every field a tool shows that it doesn't put on a line of its own is shown under the guide's
own description of it (version 3.11, 2021: the legacy API document), its trailing period left
off, so a reader sees Synology's wording. A field the guide doesn't document for the call that
sent it keeps DSM's own name, and its value is marked ``(undocumented)``: nothing says what it
means, so nobody should read meaning into it (an all-ones ``strInaAdvancedPriv`` reads like full
access, ss1). Where the guide lists a field's values, the value is shown by its name.

Each table is one reply object, named by the call that sends it (``userName`` is the one
exception: see ``CAMERA``). Section numbers are the guide's. A value outside a field's listed
names is shown as sent, marked like an undocumented field.
"""

from __future__ import annotations

UNDOCUMENTED = "(undocumented)"

# 2.3.3.1 Info GetInfo (the guide documents versions 1-5; the module calls v8). DSM sends
# ``liscenseNumber``; the guide spells it ``licenseNumber``.
INFO = {
    "version": "Version object to represent package version of Surveillance Station",
    "path": "UI path to Surveillance Station",
    "customizedPortHttp": "Customized port of Surveillance Station (HTTP)",
    "customizedPortHttps": "Customized port of Surveillance Station (HTTPS)",
    "cameraNumber": "The total number of installed cameras",
    "licenseNumber": "The total number of installed licenses",
    "liscenseNumber": "The total number of installed licenses",
    "maxCameraSupport": "Maximum number of camera support for this DS",
    "serial": "DS serial number",
    "isAdmin": "Login user is admin or not",
    "isLicenseEnough": "Is license enough or not",
    "allowSnapshot": "If user has privilege to take snapshot or not",
    "allowManualRec": "If user has privilege to do manual recording or not",
    "allowDeleteRec": "If user has privilege to delete recordings or not",
}

# 2.3.19.1 License Load (v1). The ``license`` list's items aren't documented.
LICENSE = {
    "blCMSLosthost": "Is CMS host lost",
    "keyPostponedCnt": "Number of postponed key",
    "key_max": "Maximum IP camera number in NAS",
    "key_total": "Number of total license",
    "key_used": "Number of used license",
    "license_num": "Number of license key",
    "localAcsCnt": "Number of AXIS control door",
    "localCamCnt": "Number of Acting Camera",
    "localIOCnt": "Number of IO module",
    "localKeyTotal": "Number of license in this NAS",
    "localSpeakerCnt": "Number of IP speaker",
    "localTransCnt": "Number of transaction",
    "slaveDsCnt": "Number of slave DS",
    "success": "Load successly or not",
}

# 2.3.48.2 HomeMode GetInfo (v1).
HOME = {
    "on": "Whether home mode is turned on or off",
    "reason": "Reason for the last switching of home mode",
    "rec_schedule_on": "Is the setting of recording enabled",
    "notify_on": "Is the setting of notification enabled",
    "streaming_on": "Is the setting of streaming profile enabled",
    "actrule_on": "Is the setting of action rule enabled",
    "mode_schedule_on": "Is the home mode schedule switching enabled",
    "mode_schedule": "Home mode switching schedule",
    "mode_schedule_next_time": "Next time to switch home mode by schedule",
    "cameras": "Applied cameras in home mode",
    "io_modules": "Applied IO modules in home mode",
    "geo_lat": "Latitude of home position",
    "geo_lng": "Longitude of home position",
    "geo_radius": "The radius in meters around home",
    "geo_delay_time": "Delayed time if geofence is triggered",
    "geo_mobiles": "List of binding mobile devices",
    "rec_schedule": "Recording schedule in home mode",
    "stream_profile": "Integer string to indicate stream profiles used in home mode",
    "actrules": "Which action rule is enabled in home mode",
    "custom1_det": "Customize setting 1 for detection",
    "custom2_det": "Customize setting 2 for detection",
    "custom1_di": "Customize setting 1 for digital inputs",
    "custom2_di": "Customize setting 2 for digital inputs",
    "wifi_ssid": "Wifi session id",
    "notify_event_list": "Notification setting in home mode",
}

# 2.3.4.2 Camera List (v9) reply. ``userName`` isn't in List's table: its label is the
# same Camera API's 2.3.4.1 Save (v9) parameter's, the one field labeled from another
# call (maintainer, #811: the camera's login name is shown on purpose; never its password).
CAMERA = {
    "DONum": "Digital output number",
    "DINum": "Digital input number",
    "audioCodec": "Camera audio codec",
    "channel": "Camera channel id",
    "dsId": "The id of the owner of this camera",
    "enableLowProfile": "Does low bandwidth profile enabled",
    "fov": "Field of view of the camera",
    "status": "Indicating the camera status",
    "ip": "IP address of the camera",
    "id": "Camera ID",
    "enableRecordingKeepDays": "Does the rotation occur when the limit time is reached",
    "model": "Model name of the Camera",
    "name": "Name of the camera",
    "port": "Port of the camera",
    "recordingKeepDays": "The parameter for replacement strategy",
    "recordingKeepSize": "The parameter for replacement strategy",
    "tvStandard": "Indicating the TV Standard",
    "videoCodec": "Camera video codec",
    "vendor": "Vendor of the camera",
    "userName": "Camera login user name",
}

# 2.3.4.1 <Stream Setting Object> (a camera's ``stream1``).
STREAM = {
    "fps": "Frames per second of the stream",
    "resolution": "Denoted as width * height",
    "bitrateCtrl": "The bitrate control type",
    "quality": "An integer ranged from 1 to 5 to indicate the quality of the stream",
    "constantBitrate": "The constant bitrate value",
}

# 2.3.4.3 Camera GetInfo (versions 4 to 8): the privilege fields the tool shows.
CAMERA_DETAIL = {
    "blLiveviewPriv": "live view privilege",
    "ownerDsId": "The id of the owner of this camera",
}

# 2.3.5.5 Camera.Event MotionEnum (v1): its reply and <MDParam Object>.
MOTION = {"MDParam": "The motion detection parameters"}
MD_PARAM = {
    "keep": "Define the keep the camera original setting",
    "source": "Define the detection source",
    "sensitivity": "The sensitivity's detail informations",
    "threshold": "The threshold's detail informations",
    "objectSize": "The objectSize's detail informations",
    "percentage": "The percentage's detail informations",
}

# 2.3.4.8 Camera GetCapabilityByCamId (v4-8; the module calls v8, #815). The guide lists
# ``ptzPan``, ``ptzTilt`` and ``ptzZoom`` twice: as booleans from v4 and as the numbers below
# from v5, so each takes the v4 description and the v5 values. ``ptzPresetNumber`` takes the
# first sentence of its description: the second ("0 stands for preset incapability") made it the
# module's longest label, and every key of a reply is padded to the longest (pre-QA r1); the PTZ
# summary line says what 0 means instead.
CAPABILITY = {
    "ptzPan": "Capability to perform pan action",
    "ptzTilt": "Capability to perform tilt action",
    "ptzZoom": "Capability to perform zoom action",
    "ptzHome": "Capability to perform home action",
    "ptzPresetNumber": "The maximum number of preset supported by the model",
    "ptzIris": "Capability to perform iris action",
    "ptzFocus": "Capability to perform focus action",
    "ptzAbs": "Capability to perform absolute PTZ action",
    "ptzAutoFocus": "Capability to perform auto focus action",
    "ptzDirection": "The PTZ directions that camera support",
    "ptzSpeed": "Capability to perform change speed",
    "audioOut": "Capability to perform audio output to camera",
}
CAPABILITY_VALUES: dict[str, dict[int, str]] = {
    f"ptz{action.title()}": {
        0: f"doesn't support {action} action",
        1: "support step operation",
        2: "support continuous operation",
    }
    for action in ("pan", "tilt", "zoom", "iris", "focus")
}

# 2.3.9.3 PTZ ListPreset (v1): its reply and <Preset Object>.
PTZ = {
    "total": "The number of total presets",
    "offset": "The shifted offset in the total result",
    "presets": "The preset list of the target camera",
}
PRESET = {"id": "Unique preset ID", "name": "Preset name"}

# Values the guide lists by name, by table.
CAMERA_VALUES: dict[str, dict[int, str]] = {
    "audioCodec": {
        0: "Unknown", 1: "PCM", 2: "G711", 3: "G726", 4: "AAC", 5: "AMR", 6: "UserDefine",
    },
    "tvStandard": {0: "None", 1: "NTSC", 2: "PAL"},
}  # fmt: skip
STREAM_VALUES: dict[str, dict[int, str]] = {
    "bitrateCtrl": {0: "None", 1: "Variable bitrate", 2: "Constant bitrate"},
}
