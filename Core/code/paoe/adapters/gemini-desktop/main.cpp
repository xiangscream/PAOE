// One scoped Windows UIA call. No focus changes, keystrokes, clipboard, private APIs or retry.
#define NOMINMAX
#include <windows.h>
#include <ole2.h>
#include <uiautomation.h>
#include <wrl/client.h>
#include <wrl/implements.h>
#include <algorithm>
#include <iostream>
#include <iterator>
#include <string>
#include <vector>
#include <fcntl.h>
#include <io.h>

using Microsoft::WRL::ComPtr;
using Text = std::wstring;
using Element = ComPtr<IUIAutomationElement>;
using Client = ComPtr<IUIAutomation2>;

// MSVC includes the source path in anonymous RTTI names. Keep clean builds byte-identical.
namespace paoe_gemini {
struct Refusal { const char *reason; };
void require(bool condition, const char *reason = "not_ready") {
    if (!condition) throw Refusal{reason};
}
void ok(HRESULT hr) { require(SUCCEEDED(hr)); }

struct Prop : VARIANT {
    Prop() { VariantInit(this); }
    ~Prop() { VariantClear(this); }
};
Text value(const Element &el, PROPERTYID property) {
    Prop v;
    ok(el->GetCurrentPropertyValue(property, &v));
    return v.vt == VT_BSTR && v.bstrVal ? Text(v.bstrVal, SysStringLen(v.bstrVal)) : Text{};
}
using Condition = ComPtr<IUIAutomationCondition>;
Condition type(const Client &u, int kind) {
    Prop p;
    p.vt = VT_I4;
    p.lVal = kind;
    Condition result;
    ok(u->CreatePropertyCondition(UIA_ControlTypePropertyId, p, &result));
    return result;
}
std::vector<Element> find(const Element &parent, const Condition &condition) {
    ComPtr<IUIAutomationElementArray> items;
    ok(parent->FindAll(TreeScope_Descendants, condition.Get(), &items));
    int n;
    ok(items->get_Length(&n));
    std::vector<Element> matches(n);
    for (int i=0; i<n; ++i) ok(items->GetElement(i, &matches[i]));
    return matches;
}
bool enabled(const Element &el) {
    BOOL on, hidden;
    ok(el->get_CurrentIsEnabled(&on));
    ok(el->get_CurrentIsOffscreen(&hidden));
    return on && !hidden;
}

// Only windows owned by the installed Gemini binary. Never search the desktop by title.
BOOL CALLBACK collect(HWND window, LPARAM data) {
    if (!IsWindowVisible(window) || GetWindow(window, GW_OWNER)) return TRUE;
    DWORD pid = 0;
    GetWindowThreadProcessId(window, &pid);
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return TRUE;
    wchar_t path[32768];
    DWORD size = ARRAYSIZE(path);
    BOOL found = QueryFullProcessImageNameW(process, 0, path, &size);
    CloseHandle(process);
    if (!found) return TRUE;
    wchar_t local[32768];
    DWORD count = GetEnvironmentVariableW(L"LOCALAPPDATA", local, ARRAYSIZE(local));
    if (!count || count >= ARRAYSIZE(local)) return TRUE;
    Text prefix = Text(local) + L"\\Google\\Gemini\\app-";
    Text exe(path, size);
    if (_wcsnicmp(exe.c_str(),prefix.c_str(),prefix.size()) == 0) {
        auto sep = exe.find(L'\\', prefix.size());
        if (sep != Text::npos && _wcsicmp(exe.c_str()+sep, L"\\Gemini.exe") == 0)
            reinterpret_cast<std::vector<HWND>*>(data)->push_back(window);
    }
    return TRUE;
}
Element document(const Client &u, const Text &url) {
    std::vector<HWND> windows;
    require(EnumWindows(collect, reinterpret_cast<LPARAM>(&windows)) != 0);
    Element result;
    for (auto h : windows) {
        if (!IsWindowEnabled(h) || IsIconic(h)) continue;
        Element root;
        ok(u->ElementFromHandle(h, &root));
        for (auto doc : find(root,type(u,UIA_DocumentControlTypeId))) {
            if (value(doc,UIA_ValueValuePropertyId) != url || !enabled(doc)) continue;
            require(!result, "ambiguous");
            result = doc;
        }
    }
    require(result != nullptr, "not_open");
    return result;
}
struct Form {
    Element doc, edit, submit;
    ComPtr<IUIAutomationValuePattern> field;
    Text contents;
};
void requireSame(const Client &u, const Element &first, const Element &current) {
    BOOL same = FALSE;
    ok(u->CompareElements(first.Get(),current.Get(),&same));
    require(same,"changed");
}
Form inspect(const Client &u, const Text &url, const Text &draft, const Form *previous = nullptr) {
    Form f;
    f.doc = document(u,url);
    if (previous) requireSame(u,previous->doc,f.doc);
    Prop dialog;
    dialog.vt = VT_BOOL;
    dialog.boolVal = VARIANT_TRUE;
    Condition modal;
    ok(u->CreatePropertyCondition(UIA_IsDialogPropertyId,dialog,&modal));
    require(find(f.doc,modal).empty(),"busy");
    int folders = 0, foldersAttached = 0, finished = 0;
    for (auto btn : find(f.doc,type(u,UIA_ButtonControlTypeId))) {
        if (!enabled(btn)) continue;
        auto name = value(btn,UIA_NamePropertyId);
        if (name == L"PAOE") ++folders;
        if (name == L"移除附加的文件夹") ++foldersAttached;
        if (name == L"完成") ++finished;
        require(name != L"停止回答","busy");
        if (name == L"发送") {
            require(!f.submit);
            f.submit = btn;
        }
    }
    require(folders == 1 && foldersAttached == 1, "folder");
    require(finished == 1, "busy");
    for (auto edit : find(f.doc,type(u,UIA_EditControlTypeId))) {
        if (value(edit,UIA_NamePropertyId) != L"为 Gemini 输入提示" || !enabled(edit)) continue;
        require(!f.edit);
        f.edit = edit;
    }
    require(f.edit != nullptr);
    if (previous) {
        requireSame(u,previous->edit,f.edit);
        if (previous->submit) {
            require(f.submit != nullptr,"changed");
            requireSame(u,previous->submit,f.submit);
        }
    }
    ok(f.edit->GetCurrentPatternAs(UIA_ValuePatternId, IID_PPV_ARGS(&f.field)));
    require(f.field != nullptr);
    BOOL readonly;
    ok(f.field->get_CurrentIsReadOnly(&readonly));
    require(!readonly);
    // An unsupported value is not evidence of an empty editor. Read it last.
    require(value(f.doc,UIA_ValueValuePropertyId)==url,"changed");
    Prop raw;
    ok(f.edit->GetCurrentPropertyValueEx(UIA_ValueValuePropertyId,TRUE,&raw));
    require(raw.vt == VT_BSTR);
    if (raw.bstrVal) f.contents.assign(raw.bstrVal,SysStringLen(raw.bstrVal));
    auto actual = f.contents;
    // Chromium exposes the editor's final paragraph terminator as one extra LF.
    if (!actual.empty() && actual.back()==L'\n') actual.pop_back();
    if (draft.empty()) {
        require(!f.submit && (actual.empty() || actual == L"接着提问"),"draft");
    } else {
        require(f.submit && actual == draft, "changed");
    }
    if (previous) require(f.contents==previous->contents,"changed");
    return f;
}

void checkStop(const wchar_t *path) {
    require(GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES,"stopped");
    DWORD code = GetLastError();
    require(code == ERROR_FILE_NOT_FOUND || code == ERROR_PATH_NOT_FOUND, "stopped");
}

// Subscribe before writing: Chromium publishes new controls and the user turn asynchronously.
class Change final : public Microsoft::WRL::RuntimeClass<
    Microsoft::WRL::RuntimeClassFlags<Microsoft::WRL::ClassicCom>,
    IUIAutomationStructureChangedEventHandler, IUIAutomationPropertyChangedEventHandler> {
public:
    HANDLE event=CreateEventW(nullptr,FALSE,FALSE,nullptr);
    ~Change() { if(event) CloseHandle(event); }
    HRESULT STDMETHODCALLTYPE HandleStructureChangedEvent(IUIAutomationElement*,StructureChangeType,SAFEARRAY*) override {
        SetEvent(event); return S_OK;
    }
    HRESULT STDMETHODCALLTYPE HandlePropertyChangedEvent(IUIAutomationElement*,PROPERTYID,VARIANT) override {
        SetEvent(event); return S_OK;
    }
    bool until(ULONGLONG end) {
        auto now=GetTickCount64();
        return now<end && WaitForSingleObject(event, DWORD(end-now))==WAIT_OBJECT_0;
    }
};

bool userTurn(const Client &u,const Element &doc,const Text &prefix) {
    for (auto el : find(doc,type(u,UIA_TextControlTypeId))) {
        if (value(el,UIA_NamePropertyId).find(L"你说 "+prefix)==0) return true;
    }
    return false;
}

Text readInput() {
    _setmode(_fileno(stdin),_O_BINARY);
    std::string bytes(std::istreambuf_iterator<char>(std::cin),{});
    require(!bytes.empty() && bytes.size() <= 32768 && bytes.find('\0') == std::string::npos);
    int n=MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(),int(bytes.size()),nullptr,0);
    require(n>0);
    Text text(n,0);
    require(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,bytes.data(),int(bytes.size()),text.data(),n)==n);
    return text;
}
void run(const Client &u, const Text &mode, const Text &url, const wchar_t *stop, bool &written) {
    checkStop(stop);
    if (mode == L"confirm") {
        // Read the conversation even during generation. Never touch the composer.
        Text id = readInput();
        require(id.size()==32 && id.find_first_not_of(L"0123456789abcdef")==Text::npos);
        if (userTurn(u,document(u,url),L"PAOE-"+id+L" ")) {
            std::cout<<"observed:";
            for (auto ch : id) std::cout << static_cast<char>(ch);
        } else {
            std::cout<<"unknown";
        }
        return;
    }
    Form initial = inspect(u,url,L"");
    if (mode == L"probe") {
        std::cout << "ready";
        return;
    }
    require(mode == L"send");
    Text prompt = readInput();
    require(prompt.size() > 38 && prompt.substr(0,5) == L"PAOE-" && prompt[37] == L' ');
    Text id = prompt.substr(5,32);
    require(id.find_first_not_of(L"0123456789abcdef")==Text::npos);
    auto changes=Microsoft::WRL::Make<Change>();
    require(changes && changes->event);
    PROPERTYID props[]={UIA_NamePropertyId,UIA_ValueValuePropertyId,UIA_IsEnabledPropertyId};
    ok(u->AddStructureChangedEventHandler(initial.doc.Get(),TreeScope_Subtree,nullptr,changes.Get()));
    ok(u->AddPropertyChangedEventHandlerNativeArray(initial.doc.Get(),TreeScope_Subtree,nullptr,
                                                    changes.Get(),props,ARRAYSIZE(props)));
    require(!userTurn(u,initial.doc,prompt.substr(0,38)), "changed");
    Prop input;
    input.vt = VT_BSTR;
    input.bstrVal = SysAllocString(prompt.c_str());
    require(input.bstrVal != nullptr);
    // Revalidate after reading stdin, registering handlers and checking history.
    // UIA has no atomic compare-and-set. Reserve this task for one writer.
    Form empty = inspect(u,url,L"",&initial);
    checkStop(stop);
    written = true;
    ok(empty.field->SetValue(input.bstrVal));
    Form staged;
    auto limit = GetTickCount64()+2400;
    for (;;) {
        try {
            staged=inspect(u,url,prompt);
            break;
        } catch (const Refusal &r) {
            if (std::string(r.reason)!="changed" || !changes->until(limit)) throw;
        }
    }
    requireSame(u,empty.doc,staged.doc);
    requireSame(u,empty.edit,staged.edit);
    ComPtr<IUIAutomationInvokePattern> action;
    ok(staged.submit->GetCurrentPatternAs(UIA_InvokePatternId,IID_PPV_ARGS(&action)));
    require(action != nullptr);
    // A concurrent edit after staging must not be sent as the PAOE message.
    inspect(u,url,prompt,&staged);
    checkStop(stop);
    // The invoke provider can disconnect while the document is updating.
    // Even a failed HRESULT here may have caused the native effect.
    action->Invoke();
    // An optimistic click does not imply acceptance. Missing evidence remains uncertain.
    limit=GetTickCount64()+3800;
    do {
        try {
            auto doc=document(u,url);
            if (userTurn(u,doc,prompt.substr(0,38))) {
                std::cout<<"observed:";
                for (auto ch : id) std::cout << static_cast<char>(ch);
                return;
            }
        } catch (const Refusal &r) {
            if (std::string(r.reason)=="ambiguous") throw;
        }
    } while(changes->until(limit));
    std::cout<<"unknown";
}
} // namespace paoe_gemini
int wmain(int argc, wchar_t **argv) {
    using namespace paoe_gemini;
    if (argc!=4 || FAILED(CoInitializeEx(nullptr,COINIT_MULTITHREADED))) return 1;
    bool written=false;
    try {
        Client u;
        ok(CoCreateInstance(CLSID_CUIAutomation8,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&u)));
        ok(u->put_AutoSetFocus(FALSE));
        struct Remove { IUIAutomation *ui; ~Remove() { ui->RemoveAllEventHandlers(); } } handlers{u.Get()};
        run(u,argv[1],argv[2],argv[3],written);
    } catch (const Refusal &error) {
        std::cout<<(written ? "unknown" : error.reason);
    }
    CoUninitialize();
    return 0;
}
