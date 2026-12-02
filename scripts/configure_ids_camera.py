import ctypes
import sys
import time
import numpy as np
import cv2
from pyueye import ueye

CAMERA_IP = (192, 168, 20, 10)
CAMERA_MASK = (255, 255, 255, 0)
RANGE_BEGIN = (192, 168, 20, 10)
RANGE_END = (192, 168, 20, 20)
TEST_IMAGE = "camera_test.png"


def ip_str(addr):
    b = addr.by
    return f"{int(b.by1)}.{int(b.by2)}.{int(b.by3)}.{int(b.by4)}"


def set_ip(addr, tup):
    addr.by.by1, addr.by.by2, addr.by.by3, addr.by.by4 = tup


def wait_for_camera(timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        n_cams = ueye.INT()
        ueye.is_GetNumberOfCameras(n_cams)
        if n_cams.value > 0:
            cam_list = ueye.UEYE_CAMERA_LIST(ueye.UEYE_CAMERA_INFO * n_cams.value)
            cam_list.dwCount = n_cams.value
            if ueye.is_GetCameraList(cam_list) == ueye.IS_SUCCESS:
                return cam_list.uci[0]
        time.sleep(1)
    return None


def main():
    print("Waiting for IDS uEye camera...")
    cam = wait_for_camera(timeout=15)
    if cam is None:
        print("ERROR: No IDS camera detected.")
        return 1

    dev_id = int(cam.dwDeviceID)
    print(f"Found camera: {cam.Model.decode(errors='ignore')} | Serial: {cam.SerNo.decode(errors='ignore')} | DevID: {dev_id}")

    dll = ctypes.WinDLL("uEye_api_64.dll")
    info = ueye.UEYE_ETH_DEVICE_INFO()
    ret = dll.is_GetEthDeviceInfo(
        ctypes.c_uint(dev_id | ueye.IS_USE_DEVICE_ID),
        ctypes.byref(info),
        ctypes.c_uint(ctypes.sizeof(info)),
    )
    if ret == 0:
        ad = info.infoAdapter
        hb = info.infoDevHeartbeat
        mac = hb.macDevice
        print(f"uEye Adapter ID {int(ad.dwAdapterID)}: IP={ip_str(ad.ethcfg.ipcfg.ipAddress)}/{ip_str(ad.ethcfg.ipcfg.ipSubnetmask)} DHCP={int(ad.bIsEnabledDHCP)}")
        print(f"Camera Current IP: {ip_str(hb.ipcfgCurrentIpCfg.ipAddress)}/{ip_str(hb.ipcfgCurrentIpCfg.ipSubnetmask)}")

        # Set adapter AutoConfig IP range
        ac = ueye.UEYE_ETH_AUTOCFG_IP_SETUP()
        set_ip(ac.ipAutoCfgIpRangeBegin, RANGE_BEGIN)
        set_ip(ac.ipAutoCfgIpRangeEnd, RANGE_END)
        r_ac = ueye.is_IpConfig(dev_id, mac, ueye.IPCONFIG_CMD_SET_AUTOCONFIG_IP_BYDEVICE, ac, ctypes.sizeof(ac))
        print(f"Set AutoConfig IP range ({'.'.join(map(str, RANGE_BEGIN))} - {'.'.join(map(str, RANGE_END))}): ret={r_ac}")

        # Set camera Persistent IP
        ipcfg = ueye.UEYE_ETH_IP_CONFIGURATION()
        set_ip(ipcfg.ipAddress, CAMERA_IP)
        set_ip(ipcfg.ipSubnetmask, CAMERA_MASK)
        r_ip = ueye.is_IpConfig(dev_id, mac, ueye.IPCONFIG_CMD_SET_PERSISTENT_IP, ipcfg, ctypes.sizeof(ipcfg))
        print(f"Set Camera Persistent IP ({'.'.join(map(str, CAMERA_IP))}/{'.'.join(map(str, CAMERA_MASK))}): ret={r_ip}")

    print("Waiting for camera to apply IP / starter firmware and become available...")
    hcam = ueye.HIDS(0 | ueye.IS_ALLOW_STARTER_FW_UPLOAD)
    opened = False
    for attempt in range(1, 6):
        hcam = ueye.HIDS(0 | ueye.IS_ALLOW_STARTER_FW_UPLOAD)
        ret = ueye.is_InitCamera(hcam, None)
        if ret == ueye.IS_SUCCESS:
            opened = True
            print(f"SUCCESS: Camera opened on attempt {attempt}!")
            break
        err_names = [k for k, v in vars(ueye).items() if v == ret and k.startswith("IS_")]
        print(f"  Attempt {attempt}: is_InitCamera ret={ret} ({', '.join(err_names)})")
        time.sleep(2)

    if not opened:
        print("ERROR: Could not open camera yet.")
        return 1

    try:
        sinfo = ueye.SENSORINFO()
        ueye.is_GetSensorInfo(hcam, sinfo)
        width = int(sinfo.nMaxWidth)
        height = int(sinfo.nMaxHeight)
        print(f"Sensor: {sinfo.strSensorName.decode(errors='ignore')} ({width} x {height})")

        ueye.is_SetColorMode(hcam, ueye.IS_CM_MONO8)
        bpp = 8
        mem_ptr = ueye.c_mem_p()
        mem_id = ueye.int()
        ueye.is_AllocImageMem(hcam, width, height, bpp, mem_ptr, mem_id)
        ueye.is_SetImageMem(hcam, mem_ptr, mem_id)

        # Capture a single test frame
        ret_cap = ueye.is_FreezeVideo(hcam, ueye.IS_WAIT)
        print(f"is_FreezeVideo ret={ret_cap}")
        if ret_cap == ueye.IS_SUCCESS:
            pitch = ueye.INT()
            ueye.is_GetImageMemPitch(hcam, pitch)
            arr = ueye.get_data(mem_ptr, width, height, bpp, int(pitch), copy=True)
            img = np.reshape(arr, (height, width))
            cv2.imwrite(TEST_IMAGE, img)
            print(f"Saved test image to {TEST_IMAGE} (mean={img.mean():.1f}, min={img.min()}, max={img.max()})")

        ueye.is_FreeImageMem(hcam, mem_ptr, mem_id)
    finally:
        ueye.is_ExitCamera(hcam)

    return 0


if __name__ == "__main__":
    sys.exit(main())
