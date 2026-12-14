/* Invoke Spark's thread toolbar only when its header matches the requested mail.
   Read the subject and sender from stdin. Never put them in process arguments. */
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <oleacc.h>
#include <stdio.h>
#include <string.h>

static WCHAR subject[2048], sender[2048];
static VARIANT self;
static int budget;
enum { NOT_READY = 3, WAIT_MS = 8000 };

struct thread {
    IAccessible *button, *title, *from;
    int buttons;
};

static BOOL named(IAccessible *item, const WCHAR *expected)
{
    BSTR text = NULL;
    BOOL match = IAccessible_get_accName(item, self, &text) == S_OK && text &&
                 SysStringLen(text) == (UINT)lstrlenW(expected) &&
                 !memcmp(text, expected, SysStringByteLen(text));
    SysFreeString(text);
    return match;
}

static BOOL ready(IAccessible *item)
{
    VARIANT state;
    VariantInit(&state);
    BOOL ok = IAccessible_get_accState(item, self, &state) == S_OK && V_VT(&state) == VT_I4 &&
              !(V_I4(&state) & (STATE_SYSTEM_UNAVAILABLE | STATE_SYSTEM_INVISIBLE | STATE_SYSTEM_OFFSCREEN));
    VariantClear(&state);
    return ok;
}

static BOOL done_button(IAccessible *item)
{
    return named(item, L"Done") || named(item, L"Hecho") || named(item, L"Marcar como hecho");
}

static void remember(IAccessible **slot, IAccessible *item)
{
    if (*slot) return;
    IAccessible_AddRef(item);
    *slot = item;
}

static void release_thread(struct thread *t)
{
    if (t->button) IAccessible_Release(t->button);
    if (t->title) IAccessible_Release(t->title);
    if (t->from) IAccessible_Release(t->from);
}

/* The outer document contains the thread pane. Its two toolbars contain
   the actions and subject. Only message headers can supply the sender. */
static void scan(IAccessible *obj, int parent, int documents, int depth, struct thread *pane,
                 struct thread *match, int *matches)
{
    LONG n = 0;
    if (depth > 30 || budget <= 0 || FAILED(IAccessible_get_accChildCount(obj, &n))) return;
    for (LONG i = 0; i < n && --budget > 0; i++) {
        VARIANT entry, role;
        LONG got = 0;
        IAccessible *child = NULL;
        VariantInit(&entry);
        VariantInit(&role);
        if (AccessibleChildren(obj, i, 1, &entry, &got) == S_OK && got == 1 &&
            V_VT(&entry) == VT_DISPATCH && V_DISPATCH(&entry))
            IDispatch_QueryInterface(V_DISPATCH(&entry), &IID_IAccessible, (void **)&child);
        VariantClear(&entry);
        if (!child) continue;
        if (IAccessible_get_accRole(child, self, &role) == S_OK && V_VT(&role) == VT_I4) {
            int type = V_I4(&role);
            if (type == ROLE_SYSTEM_PANE && documents == 1 && !pane) {
                struct thread candidate = {0};
                scan(child, type, documents, depth + 1, &candidate, match, matches);
                if (candidate.buttons == 1 && candidate.title && candidate.from) {
                    (*matches)++;
                    if (*matches == 1) {
                        *match = candidate;
                        candidate = (struct thread){0};
                    }
                }
                release_thread(&candidate);
            } else if (pane && documents == 1 && parent == ROLE_SYSTEM_TOOLBAR &&
                       type == ROLE_SYSTEM_PUSHBUTTON && done_button(child)) {
                pane->buttons++;
                remember(&pane->button, child);
            } else if (type == ROLE_SYSTEM_STATICTEXT) {
                if (pane && documents == 1 && parent == ROLE_SYSTEM_TOOLBAR && named(child, subject))
                    remember(&pane->title, child);
                if (pane && documents == 2 && named(child, sender))
                    remember(&pane->from, child);
            } else if (type != ROLE_SYSTEM_DOCUMENT || documents == 0 ||
                       (pane && documents == 1 && named(child, L"Email header"))) {
                scan(child, type, documents + (type == ROLE_SYSTEM_DOCUMENT), depth + 1, pane, match, matches);
            }
        }
        VariantClear(&role);
        IAccessible_Release(child);
    }
}

static BOOL read_field(WCHAR *field)
{
    char input[8192];
    if (!fgets(input, sizeof(input), stdin) || !strchr(input, '\n')) return FALSE;
    input[strcspn(input, "\r\n")] = 0;
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input, -1, field, 2048) > 1;
}

int main(int argc, char **argv)
{
    BOOL click = argc == 2 && !strcmp(argv[1], "--click");
    if ((!click && (argc != 2 || strcmp(argv[1], "--check"))) ||
        !read_field(subject) || !read_field(sender)) return 1;
    if (FAILED(CoInitialize(NULL))) return 1;
    V_VT(&self) = VT_I4;
    V_I4(&self) = CHILDID_SELF;
    /* Wine can expose the frame before Chromium populates its accessibility tree. */
    ULONGLONG deadline = GetTickCount64() + WAIT_MS;
    HWND window = NULL;
    int result = NOT_READY;
    for (; GetTickCount64() < deadline; Sleep(200)) {
        HWND current = GetForegroundWindow();
        if (window && current != window) break;
        if (!window) {
            char name[64];
            if (!current || !GetClassNameA(current, name, sizeof(name)) || strcmp(name, "Chrome_WidgetWin_1"))
                continue;
            window = current;
        }
        struct thread match = {0};
        IAccessible *root = NULL;
        int matches = 0;
        budget = 2000;
        if (AccessibleObjectFromWindow(window, OBJID_CLIENT, &IID_IAccessible, (void **)&root) != S_OK || !root)
            continue;
        scan(root, 0, 0, 0, NULL, &match, &matches);
        IAccessible_Release(root);
        BOOL valid = budget > 0 && matches == 1 && ready(match.button) && ready(match.title) &&
                     ready(match.from) && named(match.title, subject) && named(match.from, sender) &&
                     done_button(match.button) && window == GetForegroundWindow();
        if (valid && GetTickCount64() < deadline) {
            /* Once invoked, even a failed call can have changed the inbox. */
            result = 0;
            if (click && IAccessible_accDoDefaultAction(match.button, self) != S_OK) result = 1;
            release_thread(&match);
            break;
        }
        release_thread(&match);
        if (matches > 1 || budget <= 0) break;
        Sleep(120);
    }
    CoUninitialize();
    return result;
}
