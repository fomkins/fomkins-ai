// Local read-only process-state helper. No accessibility, screenshots, typing or shell execution.
import AppKit
import Foundation
import Darwin

func output(_ obj:[String:Any]) {
    if let data=try? JSONSerialization.data(withJSONObject:obj),
       let json=String(data:data,encoding:.utf8) { print(json) }
}

let a=Array(CommandLine.arguments.dropFirst())
if a.count==1 && a[0]=="running" {
    let names=NSWorkspace.shared.runningApplications.filter {
        $0.activationPolicy == .regular && !$0.isTerminated
    }.compactMap { $0.localizedName }
    output(["apps":Array(Set(names)).sorted().prefix(70).map { String($0.prefix(100)) }])
} else if a.count==2 && a[0]=="status" {
    let url=URL(fileURLWithPath:a[1],isDirectory:true)
    guard url.pathExtension.lowercased()=="app",
          let bundle=Bundle(url:url), let identifier=bundle.bundleIdentifier else {
        output(["running":false]); exit(0)
    }
    var running=false
    var active=false
    for _ in 0..<8 {
        running=NSRunningApplication.runningApplications(withBundleIdentifier:identifier).contains(where:{ !$0.isTerminated })
        active=running && NSWorkspace.shared.frontmostApplication?.bundleIdentifier == identifier
        if active { break }
        Thread.sleep(forTimeInterval:0.25)
    }
    output(["running":running,"active":active])
} else {
    output(["error":"Unsupported operation"]);exit(2)
}
