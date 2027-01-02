// Launcher for the Windows app: starts the local downloader, shows it in a window of
// its own, and keeps it running behind an icon beside the clock when that window is closed.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"slices"
	"sync"
	"syscall"
	"time"
	"unsafe"

	"github.com/jchv/go-webview2/pkg/edge"
	"github.com/jchv/go-webview2/webviewloader"
	"golang.org/x/sys/windows"
)

const (
	title     = "Facebook and Instagram Downloader"
	className = "FacebookVideoDownloaderWindow"
	width     = 1000
	height    = 664

	wmQuitNow = 0x8000 + 50 // sent by the setup file; keep the number in step with setup.nsi
	wmShow    = 0x8000 + 51 // sent when the app is started a second time
	wmTray    = 0x8000 + 52
	wmReady   = 0x8000 + 53
	wmNews    = 0x8000 + 54

	menuOpen, menuSettings, menuQuit = 1, 2, 3
)

var (
	user32   = windows.NewLazySystemDLL("user32.dll")
	shell32  = windows.NewLazySystemDLL("shell32.dll")
	dwmapi   = windows.NewLazySystemDLL("dwmapi.dll")
	gdi32    = windows.NewLazySystemDLL("gdi32.dll")
	kernel32 = windows.NewLazySystemDLL("kernel32.dll")
)

// Windows calls back into this program while it works, and Go may then move its stack. What the
// arguments point to must be on the heap, or GetMessageW writes to the old place, a message is
// lost, and the page's messages (close, minimize, drag) never arrive again.
//
//go:uintptrescapes
func call(dll *windows.LazyDLL, name string, args ...uintptr) uintptr {
	p := dll.NewProc(name)
	if p.Find() != nil { // missing on older Windows
		return 0
	}
	r, _, _ := p.Call(args...)
	return r
}

func utf16(s string) *uint16 { p, _ := windows.UTF16PtrFromString(s); return p }

var texts = map[string]*uint16{} // only used on the window's thread

// ptr is for the few fixed texts given to call. They are kept, so they can't be freed during it.
func ptr(s string) uintptr {
	if texts[s] == nil {
		texts[s] = utf16(s)
	}
	return uintptr(unsafe.Pointer(texts[s]))
}

func message(text string, flags uint32) int32 {
	r, _ := windows.MessageBox(windows.HWND(ui.hwnd), utf16(text), utf16(title), flags)
	return r
}

type rect struct{ left, top, right, bottom int32 }
type point struct{ x, y int32 }

type wndClass struct {
	size, style                        uint32
	proc                               uintptr
	clsExtra, wndExtra                 int32
	instance, icon, cursor, background uintptr
	menuName, className                *uint16
	iconSm                             uintptr
}

type notifyIcon struct {
	size        uint32
	hwnd        uintptr
	id, flags   uint32
	callback    uint32
	icon        uintptr
	tip         [128]uint16
	state, mask uint32
	info        [256]uint16
	version     uint32
	infoTitle   [64]uint16
	infoFlags   uint32
	guid        windows.GUID
	balloonIcon uintptr
}

// --- the app's state on the window's thread ---

type app struct {
	hwnd, icon  uintptr
	web         *edge.Chromium // nil when this Windows has no WebView2: then the browser shows the page
	webReady    bool
	url, data   string
	ended       chan error
	hidden      bool // started with Windows: stay beside the clock
	taskbarMade uint32

	mu      sync.Mutex
	news    []event
	keep    bool // closing the window leaves the app running
	working int
}

type event struct{ Title, Text string }

var ui = &app{ended: make(chan error, 1), keep: true}

func (a *app) tray(action uint32, e *event) {
	n := notifyIcon{hwnd: a.hwnd, id: 1, flags: 1 | 2 | 4, callback: wmTray, icon: a.icon}
	n.size = uint32(unsafe.Sizeof(n))
	tip := title
	a.mu.Lock()
	if a.working > 0 {
		tip = fmt.Sprintf("%s\n%d downloading", title, a.working)
	}
	a.mu.Unlock()
	copy(n.tip[:127], windows.StringToUTF16(tip))
	if e != nil {
		n.flags |= 0x10
		n.infoFlags = 4 | 0x20 // our own icon, large
		n.balloonIcon = a.icon
		copy(n.infoTitle[:63], windows.StringToUTF16(e.Title))
		copy(n.info[:255], windows.StringToUTF16(e.Text))
	}
	if call(shell32, "Shell_NotifyIconW", uintptr(action), uintptr(unsafe.Pointer(&n))) == 0 && action == 0 {
		log.Print("the icon beside the clock could not be added")
	}
}

func (a *app) visible() bool { return a.web != nil && call(user32, "IsWindowVisible", a.hwnd) != 0 }

func (a *app) show(tab string) {
	if a.web == nil {
		openInBrowser(a.url)
		return
	}
	if call(user32, "IsIconic", a.hwnd) != 0 {
		call(user32, "ShowWindow", a.hwnd, 9) // SW_RESTORE
	} else {
		call(user32, "ShowWindow", a.hwnd, 5)
	}
	if a.webReady {
		a.web.Show()
		a.web.Resize()
	}
	call(user32, "SetForegroundWindow", a.hwnd)
	if a.webReady {
		a.web.Focus()
		if tab != "" {
			a.web.Eval("window.showTab&&showTab('" + tab + "')")
		}
	}
}

func (a *app) close() {
	a.mu.Lock()
	keep := a.keep
	a.mu.Unlock()
	if !keep {
		a.quit(true)
		return
	}
	call(user32, "ShowWindow", a.hwnd, 0)
	if a.webReady {
		a.web.Hide() // the page rests; downloads go on in the other program
	}
	hint := filepath.Join(a.data, "tray-hint.txt")
	if _, err := os.Stat(hint); err != nil {
		os.WriteFile(hint, []byte("shown"), 0o644)
		a.tray(1, &event{"Still running here", "Click the icon to open the app. Right-click it to quit."})
	}
}

func (a *app) quit(ask bool) {
	a.mu.Lock()
	working := a.working
	a.mu.Unlock()
	if ask && working > 0 && message("A download is still running. Quit and stop it?", windows.MB_YESNO|windows.MB_ICONQUESTION|windows.MB_DEFBUTTON2) != 6 {
		return
	}
	call(user32, "DestroyWindow", a.hwnd)
}

func (a *app) menu() {
	m := call(user32, "CreatePopupMenu")
	call(user32, "AppendMenuW", m, 0, menuOpen, ptr("Open"))
	call(user32, "AppendMenuW", m, 0, menuSettings, ptr("Settings"))
	call(user32, "AppendMenuW", m, 0x800, 0, 0)
	call(user32, "AppendMenuW", m, 0, menuQuit, ptr("Quit"))
	call(user32, "SetMenuDefaultItem", m, menuOpen, 0)
	var p point
	call(user32, "GetCursorPos", uintptr(unsafe.Pointer(&p)))
	call(user32, "SetForegroundWindow", a.hwnd) // or the menu would not close on a click elsewhere
	picked := call(user32, "TrackPopupMenu", m, 0x100|0x2|0x20, uintptr(p.x), uintptr(p.y), 0, a.hwnd, 0)
	call(user32, "DestroyMenu", m)
	switch picked {
	case menuOpen:
		a.show("")
	case menuSettings:
		a.show("settings")
	case menuQuit:
		a.quit(true)
	}
}

func (a *app) proc(hwnd, msg, wp, lp uintptr) uintptr {
	switch uint32(msg) {
	case 0x0083: // WM_NCCALCSIZE: the page draws the whole window, title bar included
		if wp != 0 {
			return 0
		}
	case 0x0086: // WM_NCACTIVATE: change focus without painting the old title bar
		return call(user32, "DefWindowProcW", hwnd, msg, wp, ^uintptr(0))
	case 0x0005: // WM_SIZE
		if a.webReady {
			a.web.Resize()
		}
		return 0
	case 0x0003, 0x0216: // WM_MOVE, WM_MOVING
		if a.webReady {
			a.web.NotifyParentWindowPositionChanged()
		}
	case 0x0006: // WM_ACTIVATE
		if wp&0xffff != 0 && a.webReady {
			a.web.Focus()
		}
	case 0x02E0: // WM_DPICHANGED: moved to a screen with another scale
		r := (*rect)(*(*unsafe.Pointer)(unsafe.Pointer(&lp)))
		call(user32, "SetWindowPos", hwnd, 0, uintptr(r.left), uintptr(r.top), uintptr(r.right-r.left), uintptr(r.bottom-r.top), 0x14)
		return 0
	case 0x0010: // WM_CLOSE
		a.close()
		return 0
	case 0x0002: // WM_DESTROY
		a.tray(2, nil)
		call(user32, "PostQuitMessage", 0)
		return 0
	case wmQuitNow:
		a.quit(false)
		return 0
	case wmShow:
		a.show("")
		return 0
	case wmReady:
		if wp == 0 {
			message("The app could not start. Close it and open it again.\n\nIf it keeps happening, send the files in this folder:\n"+a.data, windows.MB_ICONERROR)
			a.quit(false)
		} else if a.web != nil {
			a.web.Navigate(a.url)
		} else if !a.hidden {
			openInBrowser(a.url)
		}
		return 0
	case wmNews:
		a.mu.Lock()
		news := a.news
		a.news = nil
		a.mu.Unlock()
		a.tray(1, nil)
		for i := range news {
			if !a.visible() || call(user32, "GetForegroundWindow") != a.hwnd {
				a.tray(1, &news[i])
			}
		}
		return 0
	case wmTray:
		switch lp & 0xffff {
		case 0x0202, 0x0405: // a click, or a click on a notification
			a.show("")
		case 0x0205:
			a.menu()
		}
		return 0
	}
	if a.taskbarMade != 0 && uint32(msg) == a.taskbarMade { // Explorer restarted and forgot every icon
		a.tray(0, nil)
		return 0
	}
	return call(user32, "DefWindowProcW", hwnd, msg, wp, lp)
}

func (a *app) makeWindow() bool {
	var instance windows.Handle
	windows.GetModuleHandleEx(0, nil, &instance)
	a.icon = call(user32, "LoadImageW", uintptr(instance), 1, 1, 0, 0, 0x40|0x8000)
	wc := wndClass{
		proc: windows.NewCallback(a.proc), instance: uintptr(instance), icon: a.icon, iconSm: a.icon,
		cursor: call(user32, "LoadCursorW", 0, 32512), background: call(gdi32, "CreateSolidBrush", 0xffffff),
		className: utf16(className),
	}
	wc.size = uint32(unsafe.Sizeof(wc))
	call(user32, "RegisterClassExW", uintptr(unsafe.Pointer(&wc)))
	a.taskbarMade = uint32(call(user32, "RegisterWindowMessageW", ptr("TaskbarCreated")))

	dpi := int32(call(user32, "GetDpiForSystem"))
	if dpi == 0 {
		dpi = 96
	}
	area := rect{0, 0, 1280, 720}
	call(user32, "SystemParametersInfoW", 0x30, 0, uintptr(unsafe.Pointer(&area)), 0)
	w, h := min(width*dpi/96, area.right-area.left), min(height*dpi/96, area.bottom-area.top)
	x, y := area.left+(area.right-area.left-w)/2, area.top+(area.bottom-area.top-h)/2

	// caption + system menu + minimize: Windows still gives the window its shadow and animations
	const style = 0x00C00000 | 0x00080000 | 0x00020000 | 0x02000000
	a.hwnd = call(user32, "CreateWindowExW", 0x40000, ptr(className), ptr(title), style,
		uintptr(x), uintptr(y), uintptr(w), uintptr(h), 0, 0, uintptr(instance), 0)
	if a.hwnd == 0 {
		return false
	}
	round, margins := uint32(2), rect{0, 0, 0, 1}
	call(dwmapi, "DwmSetWindowAttribute", a.hwnd, 33, uintptr(unsafe.Pointer(&round)), 4) // Windows 11
	call(dwmapi, "DwmExtendFrameIntoClientArea", a.hwnd, uintptr(unsafe.Pointer(&margins)))
	call(user32, "SetWindowPos", a.hwnd, 0, 0, 0, 0, 0, 0x1|0x2|0x4|0x20) // apply the frame now
	return true
}

const splash = `<!doctype html><meta charset=utf-8><body style="margin:0;height:100vh;display:grid;grid-template-columns:392px 1fr;font:600 18px 'Segoe UI',sans-serif"><div style="background:#0866ff"></div><div style="display:grid;place-items:center;color:#50555e">Starting…</div>`

func (a *app) fillWindow() {
	web := edge.NewChromium()
	web.DataPath = filepath.Join(a.data, "window")
	web.MessageCallback = func(m string) {
		switch m {
		case "drag":
			call(user32, "ReleaseCapture")
			call(user32, "PostMessageW", a.hwnd, 0xA1, 2, 0) // as if the title bar was pressed
		case "minimize":
			call(user32, "ShowWindow", a.hwnd, 6)
		case "close":
			call(user32, "PostMessageW", a.hwnd, 0x10, 0, 0)
		}
	}
	a.web = web
	if !web.Embed(a.hwnd) {
		a.web = nil
		return
	}
	a.webReady = true
	if s, err := web.GetSettings(); err == nil {
		s.PutAreDevToolsEnabled(false)
		s.PutIsStatusBarEnabled(false)
		s.PutIsZoomControlEnabled(false)
	}
	web.Resize()
	web.NavigateToString(splash)
}

// --- the downloader, a program of its own ---

// tieToUs makes Windows stop the downloader when this program ends, even after a crash.
func tieToUs(p *os.Process) {
	job, err := windows.CreateJobObject(nil, nil)
	if err != nil {
		return
	}
	info := windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION{}
	info.BasicLimitInformation.LimitFlags = windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | windows.JOB_OBJECT_LIMIT_BREAKAWAY_OK
	windows.SetInformationJobObject(job, windows.JobObjectExtendedLimitInformation,
		uintptr(unsafe.Pointer(&info)), uint32(unsafe.Sizeof(info)))
	h, err := windows.OpenProcess(windows.PROCESS_SET_QUOTA|windows.PROCESS_TERMINATE, false, uint32(p.Pid))
	if err != nil {
		return
	}
	defer windows.CloseHandle(h)
	windows.AssignProcessToJobObject(job, h)
}

func (a *app) start(exe string) (*exec.Cmd, error) {
	home := filepath.Dir(exe)
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return nil, err
	}
	port := l.Addr().(*net.TCPAddr).Port
	l.Close()
	cmd := exec.Command(filepath.Join(home, "python", "pythonw.exe"), "-I", filepath.Join(home, "app", "run.py"))
	cmd.Dir = filepath.Join(home, "app")
	cmd.Env = append(os.Environ(), "DATA_DIR="+a.data, "NO_BROWSER=1", "HOST=127.0.0.1", "APP_NAME="+title,
		"APP_EXE="+exe, fmt.Sprintf("PORT=%d", port), "FFMPEG="+filepath.Join(home, "ffmpeg", "ffmpeg.exe"))
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: windows.CREATE_NO_WINDOW}
	if err := cmd.Start(); err != nil {
		return nil, err
	}
	tieToUs(cmd.Process)
	a.url = fmt.Sprintf("http://127.0.0.1:%d/", port)
	return cmd, nil
}

var client = http.Client{Timeout: 3 * time.Second, Transport: &http.Transport{Proxy: nil}}

func ask(url string, into any) error {
	r, err := client.Get(url)
	if err != nil {
		return err
	}
	defer r.Body.Close()
	return json.NewDecoder(r.Body).Decode(into)
}

func (a *app) waitUntilReady() bool {
	for deadline := time.Now().Add(90 * time.Second); time.Now().Before(deadline); time.Sleep(150 * time.Millisecond) {
		select {
		case <-a.ended:
			return false
		default:
		}
		var v struct{ App string }
		if ask(a.url+"api/ping", &v) == nil && v.App == "facebook-video-downloader" {
			return true
		}
	}
	return false
}

// listen passes the downloader's news (saved, failed, new version) to the window's thread.
func (a *app) listen() {
	last := 0
	for ; ; time.Sleep(2 * time.Second) {
		var v struct {
			Last, Working int
			Keep          bool
			Events        []event
		}
		if ask(fmt.Sprintf("%sapi/events?after=%d", a.url, last), &v) != nil {
			continue
		}
		last = v.Last
		a.mu.Lock()
		changed := a.working != v.Working || len(v.Events) > 0
		a.working, a.keep, a.news = v.Working, v.Keep, append(a.news, v.Events...)
		a.mu.Unlock()
		if changed {
			call(user32, "PostMessageW", a.hwnd, wmNews, 0, 0)
		}
	}
}

func openInBrowser(url string) {
	windows.ShellExecute(0, utf16("open"), utf16(url), nil, nil, windows.SW_SHOWNORMAL)
}

// watcher writes the log. The WebView2 library ends the program when Windows refuses to
// make a web window, and its last log line is our only chance to offer the browser.
type watcher struct{ f *os.File }

func (w watcher) Write(p []byte) (int, error) {
	n, err := w.f.Write(p)
	if bytes.Contains(p, []byte("Creating environment failed")) || bytes.Contains(p, []byte("Creating controller failed")) {
		if ui.waitUntilReady() {
			openInBrowser(ui.url)
			message("The app is open in your browser.\n\nKeep this message open while you use it. Press OK to close the app.", windows.MB_ICONINFORMATION)
		}
	}
	return n, err
}

// alreadyRunning shows the window of the copy that runs. The mutex is kept until the app exits.
func alreadyRunning() bool {
	_, err := windows.CreateMutex(nil, false, utf16(`Local\FacebookVideoDownloader`))
	if err != windows.ERROR_ALREADY_EXISTS {
		return false
	}
	if h := call(user32, "FindWindowW", ptr(className), 0); h != 0 {
		call(user32, "AllowSetForegroundWindow", ^uintptr(0))
		call(user32, "PostMessageW", h, wmShow, 0, 0)
	}
	return true
}

func main() {
	runtime.LockOSThread()
	if alreadyRunning() {
		return
	}
	call(shell32, "SetCurrentProcessExplicitAppUserModelID", ptr("FacebookVideoDownloader"))
	exe, _ := os.Executable()
	ui.data = filepath.Join(os.Getenv("LOCALAPPDATA"), "FacebookVideoDownloader")
	ui.hidden = slices.Contains(os.Args[1:], "-background")
	os.MkdirAll(ui.data, 0o755)
	if f, err := os.Create(filepath.Join(ui.data, "launcher.txt")); err == nil {
		log.SetOutput(watcher{f})
	}

	cmd, err := ui.start(exe)
	if err != nil {
		log.Print(err)
		message("The app could not start. Install it again.\n\n"+err.Error(), windows.MB_ICONERROR)
		return
	}
	defer cmd.Process.Kill()
	go func() { err := cmd.Wait(); log.Print("downloader ended: ", err); ui.ended <- err }()

	if !ui.makeWindow() {
		log.Print("no window: ", windows.GetLastError())
		return
	}
	ui.tray(0, nil)
	version, err := webviewloader.GetInstalledVersion()
	if err != nil || version == "" {
		log.Print("no WebView2, using the browser: ", err)
	} else {
		if !ui.hidden {
			call(user32, "ShowWindow", ui.hwnd, 5)
		}
		ui.fillWindow()
		if !ui.hidden {
			ui.show("")
		}
	}
	go func() {
		ok := uintptr(0)
		if ui.waitUntilReady() {
			ok = 1
			go ui.listen()
		}
		call(user32, "PostMessageW", ui.hwnd, wmReady, ok, 0)
	}()

	var m struct {
		hwnd    uintptr
		message uint32
		wParam  uintptr
		lParam  uintptr
		time    uint32
		pt      point
		private uint32
	}
	for int32(call(user32, "GetMessageW", uintptr(unsafe.Pointer(&m)), 0, 0, 0)) > 0 {
		call(user32, "TranslateMessage", uintptr(unsafe.Pointer(&m)))
		call(user32, "DispatchMessageW", uintptr(unsafe.Pointer(&m)))
	}
}
