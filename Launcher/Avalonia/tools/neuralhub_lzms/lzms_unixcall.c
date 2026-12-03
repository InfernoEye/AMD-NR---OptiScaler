/* Experimental x64 Wine Unix-call LZMS module. No Cabinet replacement yet. */
#include <stdint.h>
#include <stddef.h>

struct lzms_args {
    const void *input;
    void *output;
    uint64_t length, capacity, written;
    uint32_t error;
};
_Static_assert(sizeof(struct lzms_args)==48, "x64 ABI");

#ifdef LZMS_UNIX
#include <string.h>
#include <wimlib.h>
#define LIMIT (64u*1024u*1024u)
static uint64_t le(const unsigned char *p, unsigned n)
{
    uint64_t v=0;
    for(unsigned i=0;i<n;i++) v|=(uint64_t)p[i]<<(8*i);
    return v;
}
static int32_t decode(void *opaque)
{
    struct lzms_args *a=opaque;
    const unsigned char *p=a->input;
    unsigned char *dst=a->output;
    uint64_t total, block, cursor=24, done=0;
    struct wimlib_decompressor *ctx=NULL;
    a->written=0; a->error=13;
    if(!p || a->length<24 || memcmp(p,"\x0a\x51\xe5\xc0",4) ||
       le(p+4,2)!=24 || p[7]!=5) return 0;
    total=le(p+8,8); block=le(p+16,8);
    if(!total || total>LIMIT || !block || block>LIMIT) return 0;
    if(!dst || a->capacity<total) {
        a->written=total; a->error=122; return 0;
    }
    if(wimlib_create_decompressor(WIMLIB_COMPRESSION_TYPE_LZMS,block,&ctx)) {
        a->error=8; return 0;
    }
    while(done<total) {
        uint64_t expected=total-done, size;
        if(expected>block) expected=block;
        if(a->length-cursor<4) goto end;
        size=le(p+cursor,4); cursor+=4;
        if(!size || size>expected || size>a->length-cursor) goto end;
        if(size==expected) memcpy(dst+done,p+cursor,size);
        else if(wimlib_decompress(p+cursor,size,dst+done,expected,ctx)) goto end;
        cursor+=size; done+=expected;
    }
    a->written=done; a->error=0;
end:
    wimlib_free_decompressor(ctx);
    return 0;
}
__attribute__((visibility("default"))) int32_t (*const __wine_unix_call_funcs[])(void *)={decode};
#else
#include <windows.h>
#include <unixlib.h>
BOOL WINAPI DllMain(HINSTANCE instance,DWORD reason,void *reserved)
{
    (void)reserved;
    if(reason==DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(instance);
        if(__wine_init_unix_call()) return FALSE;
    }
    return TRUE;
}
BOOL WINAPI CreateDecompressor(DWORD algorithm,void *alloc,void **handle)
{
    if(!handle) {SetLastError(ERROR_INVALID_PARAMETER);return FALSE;}
    *handle=NULL;
    if(algorithm!=5 || alloc) {SetLastError(ERROR_NOT_SUPPORTED);return FALSE;}
    *handle=HeapAlloc(GetProcessHeap(),0,1);
    if(!*handle) {SetLastError(ERROR_NOT_ENOUGH_MEMORY);return FALSE;}
    return TRUE;
}
BOOL WINAPI CloseDecompressor(void *handle)
{
    if(!handle) {SetLastError(ERROR_INVALID_HANDLE);return FALSE;}
    return HeapFree(GetProcessHeap(),0,handle);
}
BOOL WINAPI Decompress(void *handle,const void *input,SIZE_T length,
                      void *output,SIZE_T capacity,SIZE_T *written)
{
    struct lzms_args a={input,output,length,capacity,0,0};
    if(!handle || !written) {SetLastError(ERROR_INVALID_PARAMETER);return FALSE;}
    *written=0;
    if(WINE_UNIX_CALL(0,&a)) {SetLastError(ERROR_GEN_FAILURE);return FALSE;}
    *written=(SIZE_T)a.written;
    if(a.error) {SetLastError(a.error);return FALSE;}
    return TRUE;
}
#endif
