import AppKit
import Foundation
import WebKit
import PDFKit
import UniformTypeIdentifiers

final class Desktop: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate {
    private var window: NSWindow!
    private var web: WKWebView!
    private let quickQueue = DispatchQueue(label: "local.gptoss.v16.quick")
    private let workQueue = DispatchQueue(label: "local.gptoss.v16.work")
    private var outstanding = 0
    private var resourceRoot: URL!
    private let root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/FomkinsAI", isDirectory: true)

    func applicationDidFinishLaunching(_ notification: Notification) {
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        app.appearance = NSAppearance(named: .darkAqua)
        buildMenu(app)
        window = NSWindow(contentRect: NSRect(x:0,y:0,width:1180,height:790),
                          styleMask:[.titled,.closable,.miniaturizable,.resizable],
                          backing:.buffered,defer:false)
        window.title = "Fomkins AI · 18 Beta"
        window.minSize = NSSize(width:730,height:530)
        window.backgroundColor = NSColor(white:0.07,alpha:1)
        window.isReleasedWhenClosed=false
        let config=WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self,name:"desktop")
        config.defaultWebpagePreferences.allowsContentJavaScript=true
        web=WKWebView(frame:.zero,configuration:config)
        web.navigationDelegate=self
        web.allowsBackForwardNavigationGestures=false
        window.contentView=web
        guard let source=Bundle.main.resourceURL,
              FileManager.default.fileExists(atPath:source.appendingPathComponent("index.html").path) else {
            let alert=NSAlert(); alert.messageText="Не найдены ресурсы интерфейса"
            alert.informativeText="Повтори установку Fomkins AI / 18 Beta."
            alert.runModal(); app.terminate(nil); return
        }
        resourceRoot=source.standardizedFileURL
        if let logo = NSImage(contentsOf: source.appendingPathComponent("Fomkins.icns")) { app.applicationIconImage = logo }
        web.loadFileURL(source.appendingPathComponent("index.html"),allowingReadAccessTo:source)
        window.center(); window.makeKeyAndOrderFront(nil); app.activate(ignoringOtherApps:true)
    }

    private func buildMenu(_ app:NSApplication) {
        let menu=NSMenu()
        let appItem=NSMenuItem(); menu.addItem(appItem); let appMenu=NSMenu(); appItem.submenu=appMenu
        appMenu.addItem(withTitle:"Выйти из Fomkins AI",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let editItem=NSMenuItem(); menu.addItem(editItem)
        let edit=NSMenu(title:"Правка"); editItem.submenu=edit
        edit.addItem(withTitle:"Копировать",action:#selector(NSText.copy(_:)),keyEquivalent:"c")
        edit.addItem(withTitle:"Вставить",action:#selector(NSText.paste(_:)),keyEquivalent:"v")
        edit.addItem(withTitle:"Вырезать",action:#selector(NSText.cut(_:)),keyEquivalent:"x")
        edit.addItem(withTitle:"Выбрать всё",action:#selector(NSText.selectAll(_:)),keyEquivalent:"a")
        app.mainMenu=menu
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { true }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        if outstanding==0 { return .terminateNow }
        let a=NSAlert(); a.messageText="Задание ещё выполняется"
        a.informativeText="Дождись завершения текущего задания. Уже принятые сообщения сохранены в журнале."
        a.addButton(withTitle:"ОК"); a.runModal(); window.makeKeyAndOrderFront(nil)
        return .terminateCancel
    }

    // Only the bundled local page can navigate, and only its main frame can call the bridge.
    func webView(_ webView:WKWebView,decidePolicyFor navigationAction:WKNavigationAction,
                 decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        guard let url=navigationAction.request.url, let res=resourceRoot,
              url.isFileURL, url.standardizedFileURL.path==res.appendingPathComponent("index.html").standardizedFileURL.path else {
            decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }

    func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage) {
        guard message.name=="desktop", message.frameInfo.isMainFrame,
              let source=web.url,
              source.isFileURL, source.standardizedFileURL.path==resourceRoot.appendingPathComponent("index.html").standardizedFileURL.path,
              let body=message.body as? [String:Any], let id=body["id"] as? String,
              id.count<=120, let payload=body["payload"] as? [String:Any],
              let action=payload["action"] as? String else { return }
        if action=="pick_file" { chooseFile(id); return }
        if action=="clipboard" {
            guard let text=payload["text"] as? String,text.count<=200000 else { reply(id,["error":"Текст слишком длинный."]);return }
            NSPasteboard.general.clearContents(); NSPasteboard.general.setString(text,forType:.string)
            reply(id,["ok":true]); return
        }
        let fast:Set<String>=["load","enqueue","history","switch","new","pin_chat","rename_chat","delete_chat","cancel_queued","memory_list","memory_add","memory_delete","memory_settings","history_search","history_focus","agent_activity","agent_cancel"]
        let slow:Set<String>=["run","resolve","document","reveal","copy_request","trash_request","confirm"]
        guard fast.contains(action)||slow.contains(action) else { reply(id,["error":"Неизвестная операция."]);return }
        if slow.contains(action) { outstanding+=1 }
        let executor=fast.contains(action) ? quickQueue : workQueue
        let base=root
        executor.async { [weak self] in
            let result:[String:Any]
            do { result=try Desktop.invoke(base:base,request:payload) }
            catch { result=["error":error.localizedDescription] }
            DispatchQueue.main.async {
                guard let self=self else{return}
                if slow.contains(action) { self.outstanding=max(0,self.outstanding-1) }
                self.reply(id,result)
            }
        }
    }

    private func reply(_ id:String,_ data:[String:Any]) {
        guard let bytes=try? JSONSerialization.data(withJSONObject:[id,data]),
              let json=String(data:bytes,encoding:.utf8) else { return }
        web.evaluateJavaScript("window.receiveDesktop.apply(null,\(json))",completionHandler:nil)
    }
    private func chooseFile(_ id:String) {
        let panel=NSOpenPanel()
        panel.canChooseFiles=true; panel.canChooseDirectories=false; panel.allowsMultipleSelection=false; panel.resolvesAliases=false
        panel.allowedContentTypes=["pdf","docx","txt","md","csv","log","json","py","html","css","js"].compactMap{UTType(filenameExtension:$0)}
        panel.message="Выбранный документ анализируется локально. Его текст и ответ не записываются в журнал."
        panel.beginSheetModal(for:window) { answer in
            if answer == .OK, let url=panel.url {
                self.reply(id,["file":["path":url.path,"name":url.lastPathComponent]])
            } else { self.reply(id,["cancelled":true]) }
        }
    }

    static func invoke(base:URL,request:[String:Any]) throws -> [String:Any] {
        let process=Process(), stdout=Pipe(), stdin=Pipe()
        process.executableURL=base.appendingPathComponent(".venv/bin/python")
        process.arguments=[base.appendingPathComponent("core/desktop.py").path]
        process.currentDirectoryURL=base
        var env=ProcessInfo.processInfo.environment
        env["PATH"]=base.appendingPathComponent(".venv/bin").path+":/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONUNBUFFERED"]="1"; process.environment=env
        process.standardOutput=stdout; process.standardInput=stdin; process.standardError=FileHandle.nullDevice
        var payload=request
        if request["action"] as? String == "document",let path=request["path"] as? String {
            let url=URL(fileURLWithPath:path)
            if url.pathExtension.lowercased()=="pdf" {
                let resources=try url.resourceValues(forKeys:[.isRegularFileKey,.isSymbolicLinkKey,.fileSizeKey])
                func pdfError(_ text:String)->NSError { NSError(domain:"GPTDocument",code:2,userInfo:[NSLocalizedDescriptionKey:text]) }
                guard resources.isRegularFile==true, resources.isSymbolicLink != true,let size=resources.fileSize,size<=30*1024*1024 else { throw pdfError("Нужен обычный PDF до 30 МБ.") }
                guard let doc=PDFDocument(url:url),!doc.isLocked else { throw pdfError("PDF недоступен или защищён паролем.") }
                guard let part=request["part"] as? Int,part>=1,part<=doc.pageCount,let page=doc.page(at:part-1),let text=page.string else { throw pdfError("Нет указанной страницы или текстового слоя.") }
                let limited=String(String.UnicodeScalarView(text.unicodeScalars.prefix(3500)))
                payload.removeValue(forKey:"path"); payload["format"]="pdf"; payload["name"]=url.lastPathComponent
                payload["page_text"]=limited; payload["page_count"]=doc.pageCount
                payload["page_truncated"]=text.unicodeScalars.count>3500
            } else { payload["format"]="file" }
        }
        let data=try JSONSerialization.data(withJSONObject:payload)
        try process.run()
        stdin.fileHandleForWriting.write(data); try stdin.fileHandleForWriting.close()
        let out=stdout.fileHandleForReading.readDataToEndOfFile(); process.waitUntilExit()
        guard let obj=(try? JSONSerialization.jsonObject(with:out)) as? [String:Any] else {
            throw NSError(domain:"GPTDesktop",code:1,userInfo:[NSLocalizedDescriptionKey:"Ядро не вернуло ответ. Код \(process.terminationStatus). Проверь установку."])
        }
        return obj
    }
}
let app=NSApplication.shared
let delegate=Desktop()
app.delegate=delegate
app.run()
