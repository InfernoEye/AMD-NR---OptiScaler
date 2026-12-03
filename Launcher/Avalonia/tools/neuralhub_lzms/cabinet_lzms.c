/* Experimental Windows LZMS buffer-mode compatibility via native wimlib.
 * Built as a Wine module with winegcc; not a full Cabinet implementation.
 * Only use in an isolated test until Cabinet forwarding is verified.
 */
#include <windows.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <wimlib.h>

#define LIMIT (64u * 1024u * 1024u)
static const unsigned char magic[] = {0x0a,0x51,0xe5,0xc0};
static uint64_t le(const unsigned char *p, unsigned n)
{
    uint64_t v=0;
    for (unsigned i=0;i<n;i++) v |= (uint64_t)p[i] << (8*i);
    return v;
}
static BOOL fail(DWORD e) { SetLastError(e); return FALSE; }

BOOL WINAPI CreateDecompressor(DWORD algorithm, void *alloc, void **handle)
{
    if (!handle) return fail(ERROR_INVALID_PARAMETER);
    *handle=NULL;
    if (algorithm!=5 || alloc) return fail(ERROR_NOT_SUPPORTED);
    *handle=HeapAlloc(GetProcessHeap(),HEAP_ZERO_MEMORY,1);
    return *handle ? TRUE : fail(ERROR_NOT_ENOUGH_MEMORY);
}

BOOL WINAPI CloseDecompressor(void *handle)
{
    if (!handle) return fail(ERROR_INVALID_HANDLE);
    return HeapFree(GetProcessHeap(),0,handle);
}

BOOL WINAPI Decompress(void *handle, const void *input, SIZE_T length,
                      void *output, SIZE_T capacity, SIZE_T *written)
{
    const unsigned char *p=input;
    unsigned char *dst=output;
    struct wimlib_decompressor *ctx=NULL;
    size_t cursor=24, done=0;
    uint64_t total, block;
    if (!handle || !written || !input || length<24)
        return fail(ERROR_INVALID_PARAMETER);
    *written=0;
    if (memcmp(p,magic,4) || le(p+4,2)!=24 || p[7]!=5)
        return fail(ERROR_INVALID_DATA);
    total=le(p+8,8); block=le(p+16,8);
    if (!total || total>LIMIT || !block || block>LIMIT)
        return fail(ERROR_INVALID_DATA);
    if (!output || capacity<total) {
        *written=(SIZE_T)total;
        return fail(ERROR_INSUFFICIENT_BUFFER);
    }
    if (wimlib_create_decompressor(WIMLIB_COMPRESSION_TYPE_LZMS,(size_t)block,&ctx))
        return fail(ERROR_NOT_ENOUGH_MEMORY);
    while (done<total) {
        size_t expected=(size_t)(total-done), size;
        if (expected>block) expected=(size_t)block;
        if (length-cursor<4) goto invalid;
        size=(size_t)le(p+cursor,4); cursor+=4;
        if (!size || size>expected || size>length-cursor) goto invalid;
        if (size==expected) memcpy(dst+done,p+cursor,size);
        else if (wimlib_decompress(p+cursor,size,dst+done,expected,ctx)) goto invalid;
        cursor+=size; done+=expected;
    }
    wimlib_free_decompressor(ctx);
    *written=done;
    return TRUE;
invalid:
    wimlib_free_decompressor(ctx);
    return fail(ERROR_INVALID_DATA);
}
