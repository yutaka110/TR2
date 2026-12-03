#pragma once
#include <Windows.h>
#include <cstdint>
#pragma comment(lib,"advapi32.lib")

namespace reach {
// The full desktop Media Foundation pipeline is validated with an ordinary
// user token. AppContainer execution is unsupported, not a network failure.
struct ExecutionContext {
    bool appContainer=false;
    uint32_t error=0;
    bool AllowsVideo() const {return error==0&&!appContainer;}
};
inline ExecutionContext ReadExecutionContext(){
    HANDLE token=nullptr;
    if(!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&token))return {false,GetLastError()};
    DWORD value=0,size=0;
    const BOOL ok=GetTokenInformation(token,TokenIsAppContainer,&value,sizeof(value),&size);
    const DWORD error=ok?ERROR_SUCCESS:GetLastError();
    CloseHandle(token);
    return {value!=0,error};
}
}
