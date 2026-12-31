// Deliver one local T3 pairing invitation directly to the installed T3 app.
// Keep the invitation out of shell arguments, files and output.
import AppKit
import Foundation

let app = URL(fileURLWithPath: "/Applications/T3 Code (Beta).app")
guard Bundle(url: app)?.bundleIdentifier == "com.t3tools.t3code",
      let raw = readLine(),
      raw.hasPrefix("http://127.0.0.1:39149/pair#"),
      let url = URL(string: raw), url.host == "127.0.0.1", url.port == 39149 else { exit(2) }
var link = URLComponents()
link.scheme = "t3code"
link.host = "pair"
link.queryItems = [URLQueryItem(name: "pairingUrl", value: raw)]
guard let invitation = link.url else { exit(2) }
let options = NSWorkspace.OpenConfiguration()
options.activates = true
NSWorkspace.shared.open([invitation], withApplicationAt: app, configuration: options) { running, error in
    exit(error == nil && running?.bundleIdentifier == "com.t3tools.t3code" ? 0 : 1)
}
RunLoop.main.run(until: Date(timeIntervalSinceNow: 12))
exit(3)
