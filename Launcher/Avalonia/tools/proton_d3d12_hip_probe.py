#!/usr/bin/env python3
"""Opt-in disposable D3D12 shared-buffer -> HIP import diagnostic.

By default, tests D3D12 shared-buffer creation and CreateSharedHandle only.
Use --import-hip to attempt an experimental HIP7 import, mapping, GPU fill,
and GPU->host readback. A passing HIP readback does not establish that D3D12
can also read the same content. No installed game/Steam prefix is modified.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import community_bridge as bridge

PE_C = r"""
#define COBJMACROS
/* MinGW/Wine headers declare these D3D12 IIDs but some toolchains do
   not ship their definitions in libuuid. Emit the GUIDs in this one
   translation unit instead of depending on an external UUID library. */
#define INITGUID
#include <windows.h>
#include <d3d12.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef HRESULT (WINAPI *create_device_t)(IUnknown *, D3D_FEATURE_LEVEL,
                                            REFIID, void **);
typedef int (WINAPI *hip_init_t)(unsigned int);
typedef int (WINAPI *hip_count_t)(int *);
typedef int (WINAPI *hip_set_device_t)(int);
typedef int (WINAPI *hip_import_t)(void **, const void *);
typedef int (WINAPI *hip_map_t)(void **, void *, const void *);
typedef int (WINAPI *hip_memset_t)(void *, int, size_t);
typedef int (WINAPI *hip_memcpy_t)(void *, const void *, size_t, int);
typedef int (WINAPI *hip_destroy_t)(void *);
typedef struct { int x, y, z, w, f; } hip_channel_desc;
typedef struct {
    int resType;
    union {
        void *array;
        void *mipmap;
        struct { void *devPtr; hip_channel_desc desc; size_t sizeInBytes; } linear;
        struct { void *devPtr; hip_channel_desc desc; size_t width, height, pitchInBytes; } pitch2D;
    } res;
} hip_resource_desc;
typedef struct {
    int addressMode[3], filterMode, readMode, sRGB;
    float borderColor[4];
    int normalizedCoords;
    unsigned int maxAnisotropy;
    int mipmapFilterMode;
    float mipmapLevelBias, minMipmapLevelClamp, maxMipmapLevelClamp;
} hip_texture_desc;
_Static_assert(sizeof(hip_channel_desc) == 20, "HIP channel description ABI mismatch");
_Static_assert(sizeof(hip_resource_desc) == 64, "HIP resource description ABI mismatch");
_Static_assert(sizeof(hip_texture_desc) == 64, "HIP texture description ABI mismatch");
typedef int (WINAPI *hip_texture_create_t)(unsigned long long *, const hip_resource_desc *,
                                            const hip_texture_desc *, const void *);
typedef int (WINAPI *hip_texture_destroy_t)(unsigned long long);

static void status(const char *step, long code);

/* This diagnostic deliberately uses only a COPY queue, a readback heap,
   and a CPU fence wait. It does not claim general cross-API synchronization
   or texture/image interop. */
static int d3d12_verify_hip_write(ID3D12Device *device, ID3D12Resource *source) {
    D3D12_HEAP_PROPERTIES heap = {0};
    heap.Type = D3D12_HEAP_TYPE_READBACK;
    heap.CreationNodeMask = 1;
    heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC desc = {0};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    desc.Width = 65536;
    desc.Height = 1;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;

    ID3D12Resource *readback = NULL;
    HRESULT hr = ID3D12Device_CreateCommittedResource(
        device, &heap, D3D12_HEAP_FLAG_NONE, &desc,
        D3D12_RESOURCE_STATE_COPY_DEST, NULL, &IID_ID3D12Resource,
        (void **)&readback);
    if (FAILED(hr) || !readback) {
        status("D3D12 CreateReadbackResource", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    D3D12_COMMAND_QUEUE_DESC queue_desc = {0};
    queue_desc.Type = D3D12_COMMAND_LIST_TYPE_COPY;
    ID3D12CommandQueue *queue = NULL;
    hr = ID3D12Device_CreateCommandQueue(
        device, &queue_desc, &IID_ID3D12CommandQueue, (void **)&queue);
    if (FAILED(hr) || !queue) {
        status("D3D12 CreateCommandQueue", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    ID3D12CommandAllocator *allocator = NULL;
    hr = ID3D12Device_CreateCommandAllocator(
        device, D3D12_COMMAND_LIST_TYPE_COPY, &IID_ID3D12CommandAllocator,
        (void **)&allocator);
    if (FAILED(hr) || !allocator) {
        status("D3D12 CreateCommandAllocator", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    ID3D12GraphicsCommandList *list = NULL;
    hr = ID3D12Device_CreateCommandList(
        device, 0, D3D12_COMMAND_LIST_TYPE_COPY, allocator, NULL,
        &IID_ID3D12GraphicsCommandList, (void **)&list);
    if (FAILED(hr) || !list) {
        status("D3D12 CreateCommandList", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    /* A buffer in COMMON may be implicitly promoted to COPY_SOURCE.
       HIP memcpy completed synchronously before this function begins. */
    ID3D12GraphicsCommandList_CopyBufferRegion(list, readback, 0, source, 0, 16);
    hr = ID3D12GraphicsCommandList_Close(list);
    if (FAILED(hr)) { status("D3D12 CloseCommandList", (long)hr); return 1; }
    ID3D12CommandList *base_list = (ID3D12CommandList *)list;
    ID3D12CommandQueue_ExecuteCommandLists(queue, 1, &base_list);

    ID3D12Fence *fence = NULL;
    hr = ID3D12Device_CreateFence(
        device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void **)&fence);
    if (FAILED(hr) || !fence) {
        status("D3D12 CreateFence", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    hr = ID3D12CommandQueue_Signal(queue, fence, 1);
    if (FAILED(hr)) { status("D3D12 Signal", (long)hr); return 1; }
    if (ID3D12Fence_GetCompletedValue(fence) < 1) {
        HANDLE event = CreateEventA(NULL, FALSE, FALSE, NULL);
        if (!event) { status("D3D12 CreateEvent", GetLastError()); return 1; }
        hr = ID3D12Fence_SetEventOnCompletion(fence, 1, event);
        if (FAILED(hr)) { CloseHandle(event); status("D3D12 SetEventOnCompletion", (long)hr); return 1; }
        DWORD waited = WaitForSingleObject(event, 10000);
        CloseHandle(event);
        if (waited != WAIT_OBJECT_0) {
            status("D3D12 fence timeout or wait failure", (long)waited); return 1;
        }
    }
    D3D12_RANGE range = {0, 16};
    unsigned char *data = NULL;
    hr = ID3D12Resource_Map(readback, 0, &range, (void **)&data);
    if (FAILED(hr) || !data) {
        status("D3D12 Map readback", FAILED(hr) ? (long)hr : -1); return 1;
    }
    for (size_t i = 0; i < 16; ++i) if (data[i] != 0x5a) {
        ID3D12Resource_Unmap(readback, 0, NULL);
        status("D3D12 readback mismatch", (long)i); return 1;
    }
    ID3D12Resource_Unmap(readback, 0, NULL);
    ID3D12Fence_Release(fence);
    ID3D12GraphicsCommandList_Release(list);
    ID3D12CommandAllocator_Release(allocator);
    ID3D12CommandQueue_Release(queue);
    ID3D12Resource_Release(readback);
    status("D3D12 readback of HIP write", 0);
    return 0;
}

/* Reverse direction: submit a D3D12 upload -> shared GPU buffer copy,
   wait on the D3D12 fence, then let HIP read the imported memory.
   This does not claim general external semaphore/ownership correctness. */
static int d3d12_write_shared_buffer(ID3D12Device *device, ID3D12Resource *shared) {
    D3D12_HEAP_PROPERTIES heap = {0};
    heap.Type = D3D12_HEAP_TYPE_UPLOAD;
    heap.CreationNodeMask = 1;
    heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC desc = {0};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    desc.Width = 65536;
    desc.Height = 1;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;

    ID3D12Resource *upload = NULL;
    HRESULT hr = ID3D12Device_CreateCommittedResource(
        device, &heap, D3D12_HEAP_FLAG_NONE, &desc,
        D3D12_RESOURCE_STATE_GENERIC_READ, NULL, &IID_ID3D12Resource,
        (void **)&upload);
    if (FAILED(hr) || !upload) {
        status("D3D12 CreateUploadResource", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    D3D12_RANGE empty_read = {0, 0};
    unsigned char *data = NULL;
    hr = ID3D12Resource_Map(upload, 0, &empty_read, (void **)&data);
    if (FAILED(hr) || !data) {
        status("D3D12 Map upload", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    memset(data, 0xa5, 16);
    D3D12_RANGE written = {0, 16};
    ID3D12Resource_Unmap(upload, 0, &written);
    status("D3D12 upload buffer initialized", 0);

    D3D12_COMMAND_QUEUE_DESC queue_desc = {0};
    queue_desc.Type = D3D12_COMMAND_LIST_TYPE_COPY;
    ID3D12CommandQueue *queue = NULL;
    hr = ID3D12Device_CreateCommandQueue(
        device, &queue_desc, &IID_ID3D12CommandQueue, (void **)&queue);
    if (FAILED(hr) || !queue) {
        status("D3D12 upload CreateCommandQueue", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    ID3D12CommandAllocator *allocator = NULL;
    hr = ID3D12Device_CreateCommandAllocator(
        device, D3D12_COMMAND_LIST_TYPE_COPY, &IID_ID3D12CommandAllocator,
        (void **)&allocator);
    if (FAILED(hr) || !allocator) {
        status("D3D12 upload CreateCommandAllocator", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    ID3D12GraphicsCommandList *list = NULL;
    hr = ID3D12Device_CreateCommandList(
        device, 0, D3D12_COMMAND_LIST_TYPE_COPY, allocator, NULL,
        &IID_ID3D12GraphicsCommandList, (void **)&list);
    if (FAILED(hr) || !list) {
        status("D3D12 upload CreateCommandList", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    /* The COMMON shared resource decays from the prior COPY_SOURCE use
       when the preceding queue execution completes. */
    ID3D12GraphicsCommandList_CopyBufferRegion(list, shared, 0, upload, 0, 16);
    hr = ID3D12GraphicsCommandList_Close(list);
    if (FAILED(hr)) {
        status("D3D12 upload CloseCommandList", (long)hr);
        return 1;
    }
    ID3D12CommandList *base = (ID3D12CommandList *)list;
    ID3D12CommandQueue_ExecuteCommandLists(queue, 1, &base);
    ID3D12Fence *fence = NULL;
    hr = ID3D12Device_CreateFence(
        device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void **)&fence);
    if (FAILED(hr) || !fence) {
        status("D3D12 upload CreateFence", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    hr = ID3D12CommandQueue_Signal(queue, fence, 1);
    if (FAILED(hr)) {
        status("D3D12 upload Signal", (long)hr);
        return 1;
    }
    if (ID3D12Fence_GetCompletedValue(fence) < 1) {
        HANDLE event = CreateEventA(NULL, FALSE, FALSE, NULL);
        if (!event) {
            status("D3D12 upload CreateEvent", GetLastError());
            return 1;
        }
        hr = ID3D12Fence_SetEventOnCompletion(fence, 1, event);
        if (FAILED(hr)) {
            CloseHandle(event);
            status("D3D12 upload SetEventOnCompletion", (long)hr);
            return 1;
        }
        DWORD waited = WaitForSingleObject(event, 10000);
        CloseHandle(event);
        if (waited != WAIT_OBJECT_0) {
            status("D3D12 upload fence timeout", (long)waited);
            return 1;
        }
    }
    ID3D12Fence_Release(fence);
    ID3D12GraphicsCommandList_Release(list);
    ID3D12CommandAllocator_Release(allocator);
    ID3D12CommandQueue_Release(queue);
    ID3D12Resource_Release(upload);
    status("D3D12 upload to shared buffer", 0);
    return 0;
}

typedef struct {
    int type;
    union { int fd; struct { void *handle; const void *name; } win32; } handle;
    unsigned long long size;
    unsigned int flags;
    unsigned int reserved[16];
} hip_external_memory_desc;
typedef struct {
    unsigned long long offset;
    unsigned long long size;
    unsigned int flags;
    unsigned int reserved[16];
} hip_external_buffer_desc;
_Static_assert(sizeof(hip_external_memory_desc) == 104, "HIP7 external memory ABI");
_Static_assert(sizeof(hip_external_buffer_desc) == 88, "HIP7 mapped buffer ABI");

static void status(const char *step, long code) {
    char filename[MAX_PATH];
    DWORD length = GetModuleFileNameA(NULL, filename, sizeof(filename));
    if (length && length < sizeof(filename)) {
        char *slash = strrchr(filename, '\\');
        if (slash) {
            strcpy(slash + 1, "d3d12-hip-stage.txt");
            FILE *file = fopen(filename, "wb");
            if (file) { fprintf(file, "%s: %ld\n", step, code); fclose(file); }
        }
    }
    fprintf(stderr, "D3D12-HIP stage %s code %ld\n", step, code);
}
/* Save HRESULT and raw handle independently: vkd3d/Wine may report
   S_OK without filling the HANDLE output from D3DKMTShareObjects. */
static void handle_details(const char *label, HRESULT hr, HANDLE handle, DWORD last_error) {
    char filename[MAX_PATH];
    DWORD length = GetModuleFileNameA(NULL, filename, sizeof(filename));
    if (!length || length >= sizeof(filename)) return;
    char *slash = strrchr(filename, '\\');
    if (!slash) return;
    strcpy(slash + 1, "d3d12-hip-handle-details.txt");
    FILE *file = fopen(filename, "ab");
    if (!file) return;
    fprintf(file, "%s hr=0x%08lx handle=%p last_error=%lu\n",
            label, (unsigned long)(uint32_t)hr, handle, (unsigned long)last_error);
    fclose(file);
}
#define CHECK_HR(step, value) do { HRESULT hr = (value); \
    if (FAILED(hr)) { status(step, (long)hr); return 1; } } while (0)
#define CHECK_HIP(step, value) do { int rc = (value); \
    if (rc) { status(step, rc); return 1; } } while (0)

int main(int argc, char **argv) {
    const int texture_from_import = argc > 1 && !strcmp(argv[1], "--texture-from-import");
    const int import_hip = argc > 1 && (!strcmp(argv[1], "--import-hip") || !strcmp(argv[1], "--d3d12-readback") || !strcmp(argv[1], "--bidirectional") || texture_from_import);
    const int d3d12_readback = argc > 1 && (!strcmp(argv[1], "--d3d12-readback") || !strcmp(argv[1], "--bidirectional") || texture_from_import);
    const int bidirectional = argc > 1 && (!strcmp(argv[1], "--bidirectional") || texture_from_import);
    HMODULE d3d12 = LoadLibraryA("d3d12.dll");
    if (!d3d12) {
        status("LoadLibrary(d3d12.dll)", (long)GetLastError()); return 1;
    }
    create_device_t create = (create_device_t)GetProcAddress(d3d12, "D3D12CreateDevice");
    if (!create) { status("D3D12CreateDevice export", -1); return 1; }

    ID3D12Device *device = NULL;
    CHECK_HR("D3D12CreateDevice",
             create(NULL, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void **)&device));
    status("D3D12CreateDevice", 0);

    D3D12_HEAP_PROPERTIES heap = {0};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    heap.CreationNodeMask = 1;
    heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC desc = {0};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    desc.Width = 65536;
    desc.Height = 1;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    D3D12_HEAP_FLAGS flags =
        D3D12_HEAP_FLAG_SHARED | D3D12_HEAP_FLAG_ALLOW_ONLY_BUFFERS;

    ID3D12Resource *resource = NULL;
    HRESULT hr = ID3D12Device_CreateCommittedResource(
        device, &heap, flags, &desc, D3D12_RESOURCE_STATE_COMMON,
        NULL, &IID_ID3D12Resource, (void **)&resource);
    if (FAILED(hr)) {
        status("CreateCommittedResource(shared-buffer)", (long)hr); return 1;
    }
    status("CreateCommittedResource(shared-buffer)", 0);

    HANDLE handle = NULL;
    SetLastError(0);
    hr = ID3D12Device_CreateSharedHandle(
        device, (ID3D12DeviceChild *)resource, NULL, GENERIC_ALL, NULL, &handle);
    DWORD share_error = GetLastError();
    handle_details("resource", hr, handle, share_error);
    if (FAILED(hr) || !handle || handle == INVALID_HANDLE_VALUE) {
        /* A shared HEAP is a distinct D3D12 export path. Try it only in
           diagnostics mode, never silently substitute it for the resource
           handle expected by the optional HIP importer. */
        if (!import_hip) {
            D3D12_HEAP_DESC shared_heap_desc = {0};
            shared_heap_desc.SizeInBytes = 65536;
            shared_heap_desc.Properties = heap;
            shared_heap_desc.Flags = flags;
            ID3D12Heap *shared_heap = NULL;
            HRESULT heap_hr = ID3D12Device_CreateHeap(
                device, &shared_heap_desc, &IID_ID3D12Heap, (void **)&shared_heap);
            handle_details("CreateHeap", heap_hr, (HANDLE)shared_heap, GetLastError());
            if (SUCCEEDED(heap_hr) && shared_heap) {
                HANDLE heap_handle = NULL;
                SetLastError(0);
                HRESULT export_hr = ID3D12Device_CreateSharedHandle(
                    device, (ID3D12DeviceChild *)shared_heap, NULL, GENERIC_ALL,
                    NULL, &heap_handle);
                handle_details("heap", export_hr, heap_handle, GetLastError());
                if (heap_handle && heap_handle != INVALID_HANDLE_VALUE)
                    CloseHandle(heap_handle);
                ID3D12Heap_Release(shared_heap);
            }
        }
        status("CreateSharedHandle(resource)", FAILED(hr) ? (long)hr : -1);
        return 1;
    }
    status("CreateSharedHandle(resource)", 0);

    if (import_hip) {
        HMODULE hip = LoadLibraryA("amdhip64_7.dll");
        if (!hip) { status("LoadLibrary(amdhip64_7.dll)", GetLastError()); return 1; }
        hip_init_t init = (hip_init_t)GetProcAddress(hip, "hipInit");
        hip_count_t count_fn = (hip_count_t)GetProcAddress(hip, "hipGetDeviceCount");
        hip_set_device_t set_device = (hip_set_device_t)GetProcAddress(hip, "hipSetDevice");
        hip_import_t import = (hip_import_t)GetProcAddress(hip, "hipImportExternalMemory");
        hip_map_t map = (hip_map_t)GetProcAddress(hip, "hipExternalMemoryGetMappedBuffer");
        hip_memset_t fill = (hip_memset_t)GetProcAddress(hip, "hipMemset");
        hip_memcpy_t copy = (hip_memcpy_t)GetProcAddress(hip, "hipMemcpy");
        hip_destroy_t destroy = (hip_destroy_t)GetProcAddress(hip, "hipDestroyExternalMemory");
        hip_texture_create_t texture_create = texture_from_import ?
            (hip_texture_create_t)GetProcAddress(hip, "hipCreateTextureObject") : NULL;
        hip_texture_destroy_t texture_destroy = texture_from_import ?
            (hip_texture_destroy_t)GetProcAddress(hip, "hipDestroyTextureObject") : NULL;
        if (!(init && count_fn && set_device && import && map && fill && copy && destroy) ||
            (texture_from_import && !(texture_create && texture_destroy))) {
            status("required HIP exports", -1); return 1;
        }
        int count = 0;
        CHECK_HIP("hipInit", init(0));
        CHECK_HIP("hipGetDeviceCount", count_fn(&count));
        if (count < 1) { status("no HIP GPU", -1); return 1; }
        CHECK_HIP("hipSetDevice", set_device(0));
        /* Ordinary D3D12 buffer allocations use 64 KiB alignment.
           Our 65536-byte committed buffer is exactly one such unit.
           Avoid the aggregate-return GetResourceAllocationInfo C macro,
           which requires optional WIDL C inline wrappers on some Wine
           development headers. This probe does not use tight alignment. */
        const unsigned long long allocation_bytes = 65536;
        if (desc.Width != allocation_bytes || desc.Alignment != 0) {
            status("unsupported buffer alignment", -1); return 1;
        }
        hip_external_memory_desc external = {0};
        external.type = 5; /* hipExternalMemoryHandleTypeD3D12Resource */
        external.handle.win32.handle = handle;
        external.size = allocation_bytes;
        void *memory = NULL;
        CHECK_HIP("hipImportExternalMemory", import(&memory, &external));
        if (!memory) { status("hipImportExternalMemory(null)", -1); return 1; }
        status("hipImportExternalMemory", 0);
        hip_external_buffer_desc buffer = {0};
        buffer.size = desc.Width;
        void *ptr = NULL;
        CHECK_HIP("hipExternalMemoryGetMappedBuffer", map(&ptr, memory, &buffer));
        if (!ptr) { status("hipExternalMemoryGetMappedBuffer(null)", -1); return 1; }
        status("hipExternalMemoryGetMappedBuffer", 0);
        if (texture_from_import) {
            /* The same D3D12-shared allocation is now used as a HIP pitched
               2D texture object, not just as a HIP linear pointer. This
               does NOT validate shader sampling or D3D12 texture layouts. */
            hip_resource_desc resource_desc = {0};
            resource_desc.resType = 3; /* hipResourceTypePitch2D */
            resource_desc.res.pitch2D.devPtr = ptr;
            resource_desc.res.pitch2D.desc.x = 8;
            resource_desc.res.pitch2D.desc.f = 1; /* unsigned */
            resource_desc.res.pitch2D.width = 16;
            resource_desc.res.pitch2D.height = 2;
            resource_desc.res.pitch2D.pitchInBytes = 512;
            hip_texture_desc texture_desc = {0};
            texture_desc.addressMode[0] = 1; /* clamp */
            texture_desc.addressMode[1] = 1;
            texture_desc.addressMode[2] = 1;
            unsigned long long texture_handle = 0;
            CHECK_HIP("hipCreateTextureObject(imported D3D12 buffer)",
                      texture_create(&texture_handle, &resource_desc, &texture_desc, NULL));
            if (!texture_handle) {
                status("hipCreateTextureObject(imported D3D12 buffer) null", -1);
                return 1;
            }
            CHECK_HIP("hipDestroyTextureObject(imported D3D12 buffer)",
                      texture_destroy(texture_handle));
            status("HIP imported D3D12 buffer texture object", 0);
        }
        CHECK_HIP("hipMemset(imported buffer)", fill(ptr, 0x5a, 16));
        unsigned char bytes[16] = {0};
        CHECK_HIP("hipMemcpy(imported buffer D2H)", copy(bytes, ptr, sizeof(bytes), 2));
        for (size_t i = 0; i < sizeof(bytes); ++i) if (bytes[i] != 0x5a) {
            status("HIP imported buffer readback mismatch", -1); return 1;
        }
        if (d3d12_readback && d3d12_verify_hip_write(device, resource))
            return 1;
        if (bidirectional) {
            if (d3d12_write_shared_buffer(device, resource))
                return 1;
            unsigned char roundtrip[16] = {0};
            CHECK_HIP("hipMemcpy(D3D12 written buffer D2H)",
                      copy(roundtrip, ptr, sizeof(roundtrip), 2));
            for (size_t i = 0; i < sizeof(roundtrip); ++i) {
                if (roundtrip[i] != 0xa5) {
                    status("HIP readback of D3D12 write mismatch", (long)i);
                    return 1;
                }
            }
            status("HIP readback of D3D12 write", 0);
        }
        CHECK_HIP("hipDestroyExternalMemory", destroy(memory));
        status("HIP imported buffer round-trip", 0);
    }
    CloseHandle(handle);
    ID3D12Resource_Release(resource);
    ID3D12Device_Release(device);
    status(texture_from_import ? "D3D12 imported HIP texture object and bidirectional buffer passed" :
           bidirectional ? "Bidirectional D3D12 HIP shared buffer passed" :
           d3d12_readback ? "D3D12 readback of HIP imported memory passed" :
           import_hip ? "D3D12 to HIP imported memory passed" :
           "D3D12 shared handle passed", 0);
    return 0;
}
"""


def verify_package(package: Path) -> tuple[Path, Path, Path]:
    package = package.expanduser().resolve(strict=True)
    if not bridge.package_is_ready(package, "lmxxf", bridge.DEFAULT_HOST_VERSION):
        raise ValueError("Selected package is not a verified default-host lmxxf package.")
    if bridge.experimental_hip7_receipt(package) is None:
        raise ValueError("HIP7 checksum receipt missing or invalid.")
    root = package / "amdnr-linux"
    dll = root / "x86_64-windows/amdhip64_7.dll"
    unix = root / "x86_64-unix/amdhip64_7.so"
    hip = root / "rocm/lib/libamdhip64.so.7"
    if not all(x.is_file() and not x.is_symlink() for x in (dll, unix, hip)):
        raise ValueError("Prepared HIP7 bridge files missing.")
    return dll, unix, hip


def probe(proton: Path, *, package: Path | None = None,
          import_hip: bool = False, d3d12_readback: bool = False,
          bidirectional: bool = False,
          texture_from_import: bool = False,
          compiler: str = "winegcc",
          timeout: int = 120) -> dict:
    if timeout < 10 or timeout > 600:
        raise ValueError("Timeout must be between 10 and 600 seconds.")
    proton = proton.expanduser().resolve(strict=True)
    if proton.name != "proton" or not proton.is_file() or not os.access(proton, os.X_OK):
        raise ValueError("Select an executable Proton launcher named 'proton'.")
    if texture_from_import and not (bidirectional and d3d12_readback and import_hip):
        raise ValueError("--texture-from-import requires --bidirectional --d3d12-readback --import-hip.")
    if bidirectional and not (d3d12_readback and import_hip):
        raise ValueError("--bidirectional requires --d3d12-readback and --import-hip.")
    if d3d12_readback and not import_hip:
        raise ValueError("--d3d12-readback requires --import-hip.")
    if import_hip and package is None:
        raise ValueError("--import-hip requires --package with the verified HIP7 bridge.")
    if not shutil.which(compiler):
        raise ValueError("winegcc compiler required.")
    # A verified AMDNR package already carries its own patched vkd3d
    # pair. Stage it only beside the disposable PE to compare against
    # Proton's built-in vkd3d without changing the installed runner.
    prepared = verify_package(package) if package is not None else None
    d3d12_pair = None
    if prepared:
        resolved = package.expanduser().resolve(strict=True)
        pair = (resolved / "d3d12.dll", resolved / "d3d12core.dll")
        if not all(x.is_file() and not x.is_symlink() for x in pair):
            raise ValueError("Verified package is missing its D3D12 DLL pair.")
        d3d12_pair = pair
    with tempfile.TemporaryDirectory(prefix="amdnr-d3d12-hip-") as work:
        scratch = Path(work)
        source = scratch / "probe.c"
        exe = scratch / "probe.exe"
        source.write_text(PE_C, encoding="utf-8")
        build = subprocess.run(
            [compiler, "-b", "x86_64-w64-mingw32", "-m64", "-O2",
             str(source), "-o", str(exe), "-luuid"],
            cwd=scratch, capture_output=True, text=True, timeout=timeout)
        if build.returncode:
            raise ValueError("D3D12 Windows PE compilation failed: " +
                             (build.stdout + "\n" + build.stderr)[-5000:])
        if not exe.is_file():
            raise ValueError("Compiler did not produce an x64 PE file.")
        with exe.open("rb") as executable:
            if executable.read(2) != b"MZ":
                raise ValueError("Compiler did not produce an x64 PE file.")
        compat = scratch / "compatdata"
        compat.mkdir(mode=0o700)
        env = os.environ.copy()
        env.update({
            "STEAM_COMPAT_DATA_PATH": str(compat),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam/root"),
            "WINEPREFIX": str(compat / "pfx"),
            "WINEARCH": "win64",
            "SteamAppId": "0",
            "SteamGameId": "0",
            "HOME": str(scratch),
            "XDG_CACHE_HOME": str(scratch / "cache"),
            "XDG_CONFIG_HOME": str(scratch / "config"),
            "WINEDEBUG": "-all,+loaddll",
        })
        if d3d12_pair:
            for source_dll in d3d12_pair:
                shutil.copy2(source_dll, scratch / source_dll.name)
            env["WINEDLLOVERRIDES"] = "d3d12=n,b;d3d12core=n,b"
        if import_hip:
            assert prepared is not None
            dll, unix, hip = prepared
            shutil.copy2(dll, scratch / "amdhip64_7.dll")
            env["WINEDLLPATH"] = str(unix.parent.parent)
            env["WINEDLLOVERRIDES"] += ";amdhip64_7=b,n"
            env["AMDNR_HIP_LIBRARY"] = str(hip)
            env["AMDNR_HIP_TRACE"] = "1"
            env["LD_LIBRARY_PATH"] = str(hip.parent) + (
                ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        command = [str(proton), "run", str(exe)]
        if texture_from_import:
            command.append("--texture-from-import")
        elif bidirectional:
            command.append("--bidirectional")
        elif d3d12_readback:
            command.append("--d3d12-readback")
        elif import_hip:
            command.append("--import-hip")
        result = subprocess.run(
            command, cwd=scratch, env=env, capture_output=True,
            text=True, timeout=timeout)
        stage_file = scratch / "d3d12-hip-stage.txt"
        stage = (stage_file.read_text(encoding="utf-8").strip()[:250]
                 if stage_file.is_file() and not stage_file.is_symlink() else None)
        detail_file = scratch / "d3d12-hip-handle-details.txt"
        handle_details_text = (detail_file.read_text(encoding="utf-8").strip()[:1000]
                               if detail_file.is_file() and not detail_file.is_symlink()
                               else None)
        expected = ("D3D12 imported HIP texture object and bidirectional buffer passed: 0"
                    if texture_from_import else
                    "Bidirectional D3D12 HIP shared buffer passed: 0"
                    if bidirectional else
                    "D3D12 readback of HIP imported memory passed: 0"
                    if d3d12_readback else
                    "D3D12 to HIP imported memory passed: 0" if import_hip
                    else "D3D12 shared handle passed: 0")
        return {
            "passed": result.returncode == 0 and stage == expected,
            "returncode": result.returncode,
            "stage": stage,
            "shared_handle_details": handle_details_text,
            "import_hip_requested": import_hip,
            "d3d12_readback_requested": d3d12_readback,
            "bidirectional_requested": bidirectional,
            "texture_from_import_requested": texture_from_import,
            "private_vkd3d_requested": d3d12_pair is not None,
            "private_vkd3d_load_log": [line[-450:] for line in result.stderr.splitlines()
                                       if ("d3d12.dll" in line.lower() or
                                           "d3d12core.dll" in line.lower())][-12:],
            "proton": str(proton),
            "stderr_tail": result.stderr[-2500:],
            "temporary_prefix": True,
            "game_files_modified": False,
            "scope": ("HIP pitch2D texture object created and destroyed from an imported D3D12 "
                      "shared buffer; HIP->D3D12 and D3D12->HIP round-trip checked. Does NOT "
                      "prove texture sampling, D3D12 texture sharing, or NeuralHub rendering"
                      if texture_from_import else
                      "HIP->D3D12 and D3D12->HIP shared-buffer patterns validated with sequential fence waits; "
                      "does not prove general cross-API ownership/semaphore synchronization or NeuralHub rendering"
                      if bidirectional else
                      "HIP write of D3D12 shared buffer verified through D3D12 copy queue and readback; "
                      "does not validate general external synchronization or NeuralHub rendering"
                      if d3d12_readback else
                      "HIP imported-buffer fill/readback, not D3D12 readback nor NeuralHub rendering"
                      if import_hip else
                      "D3D12 shared handle creation only; HIP import not attempted"),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proton", type=Path, required=True)
    parser.add_argument("--package", type=Path,
                        help="Use verified package's private D3D12 DLL pair only in scratch; also required for HIP import")
    parser.add_argument("--import-hip", action="store_true",
                        help="Experimental D3D12 shared handle -> HIP import and readback")
    parser.add_argument("--d3d12-readback", action="store_true",
                        help="After --import-hip, copy HIP-written bytes using D3D12 and validate readback")
    parser.add_argument("--texture-from-import", action="store_true",
                        help="After --bidirectional, create a HIP pitched texture object using the D3D12 imported buffer")
    parser.add_argument("--bidirectional", action="store_true",
                        help="After --import-hip --d3d12-readback, verify D3D12 writes read back by HIP")
    parser.add_argument("--compiler", default="winegcc")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    try:
        report = probe(args.proton, package=args.package, import_hip=args.import_hip,
                       d3d12_readback=args.d3d12_readback,
                       bidirectional=args.bidirectional,
                       texture_from_import=args.texture_from_import,
                       compiler=args.compiler, timeout=args.timeout)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"passed": False, "error": str(error)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
