// Optional macOS smoke test of the local preview. See P1.7.zh.md.
import AppKit
import Foundation
import WebKit

@MainActor
final class Exercise: NSObject, WKNavigationDelegate {
  let view: WKWebView
  var stage = 0
  var waiting = false
  var timer: Timer?
  init(_ url: URL) {
    let config = WKWebViewConfiguration()
    config.websiteDataStore = .nonPersistent()
    view = WKWebView(frame: NSRect(x: 0, y: 0, width: 390, height: 844), configuration: config)
    super.init()
    view.navigationDelegate = self
    view.load(URLRequest(url: url))
    timer = Timer.scheduledTimer(withTimeInterval: 0.6, repeats: true) { [weak self] _ in
      Task { @MainActor in self?.step() }
    }
  }
  func abort(_ msg: String) -> Never {
    print("FAILED WebKit", stage, msg)
    exit(1)
  }
  func webView(
    _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
    withError error: Error
  ) { abort(error.localizedDescription) }
  func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
    abort(error.localizedDescription)
  }
  func step() {
    if view.isLoading || waiting { return }
    waiting = true
    // WebKit may omit a valid origin on POST when the page uses no-referrer.
    let js = """
      (() => {
        const q=id=>document.getElementById(id);
        if (!q('sample'))return 'wait';
        const width=document.documentElement.scrollWidth;
        if (width>390) return 'width '+width;
        if (document.documentElement.dataset.host!=='preview') return 'unexpected scope';
        switch (\(stage)) {
        case 0:
          if (!document.documentElement.dataset.ready)return 'wait';
          if (q('sample').value!=='' || q('liveOptions').hidden || q('publicAddress').disabled
              || q('publicAddress').value || q('rpcConsent').checked || !q('archiveOptions').hidden)
            return 'wallet input missing or consent prefilled';
          q('publicAddress').value='0x'+'11'.repeat(20);
          q('publicAddress').dispatchEvent(new Event('input'));
          q('readBtn').click();
          if (!q('readStatus').textContent.includes('确认') || q('readBtn').disabled)
            return 'request before consent';
          q('demoRehearsal').click();
          return 'go';
        case 1:
          if (q('demoRehearsal').disabled) return 'wait';
          if (q('statement').hidden || q('publicAddress').value || !q('conditional').hidden)
            return 'account rehearsal: '+q('readStatus').textContent;
          const sample=JSON.parse(q('statementBody').querySelector('pre').textContent);
          if (sample.source!=='PUBLIC_ARCHIVE' || sample.status!=='SUCCESS'
              || sample.sections.length!==6 || q('statementBody').querySelector('details').open
              || sample.original.native_probe.received_wei!=='0'
              || sample.funded.native_probe.received_wei!=='10000000000000000')
            return 'account report';
          q('demoMode').click();
          if (q('sample').value!=='erc721' || q('publicAddress').value
              || !q('publicAddress').disabled) return 'wallet leaked to demo';
          q('readBtn').click(); return 'go';
        case 2:
          if (q('readBtn').disabled) return 'wait';
          if (q('conditional').hidden || !q('simulate').disabled || q('assume').checked)
            return 'snapshot: '+q('readStatus').textContent;
          q('assume').click();
          if (q('simulate').disabled)return 'assumption';
          q('simulate').click();
          return 'go';
        case 3:
          if (q('assume').disabled)return 'wait';
          if (q('statement').hidden||!q('statementBody').innerText.includes('条件切换已模拟'))
            return 'result: '+q('simulation').innerText;
          const record=JSON.parse(q('statementBody').querySelector('pre').textContent);
          if (record.executionChain!==31337 || record.executionHost!=='LOCAL_PREVIEW'
              || record.sample!=='erc721' || record.block!==26679832
              || record.assetResults[0].operations.denied.status!=='EXPECTED_DENIAL'
              || q('evidence').hidden || q('reportHtml').hidden)
            return 'report';
          q('clearBtn').click();
          if(!q('clearDialog').open)return 'clear dialog';
          q('clearNow').click();
          return 'go';
        case 4:
          if(!q('clearSuccess').hidden && q('statement').hidden
              && q('statementBody').innerText.length===0) return 'done';
          if(q('clearError').textContent)return 'clear: '+q('clearError').textContent;
          return 'wait';
        }
        return 'unexpected stage';
      })()
      """
    view.evaluateJavaScript(js) { [weak self] value, error in
      guard let s = self else { return }
      s.waiting = false
      if let error = error { s.abort(error.localizedDescription) }
      switch value as? String {
      case "wait": return
      case "go":
        print("PASS WebKit step", s.stage)
        s.stage += 1
      case "done":
        print(
          "PASS macOS WKWebView 390px: consent, account report, separate asset demo, EELS, clear, no overflow")
        exit(0)
      default: s.abort(String(describing: value))
      }
    }
  }
}
@main struct Program {
  @MainActor static func main() {
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let url = URL(string: "http://127.0.0.1:8788/")!
    let exercise = Exercise(url)
    DispatchQueue.main.asyncAfter(deadline: .now() + 255) { exercise.abort("timeout") }
    app.run()
  }
}
