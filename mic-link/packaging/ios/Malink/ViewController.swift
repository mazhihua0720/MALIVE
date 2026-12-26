import UIKit
import WebKit

/// Malink iOS 呼叫端：WKWebView 承载电脑端自带的手机页面（https://电脑IP:8443）。
/// 首次启动原生配置页填电脑地址（或进入后点底部 ＋ 扫码）；自签证书自动放行；
/// 麦克风/相机权限由 WKWebView 代理回调授予。
class ViewController: UIViewController, WKNavigationDelegate, WKUIDelegate {

    private var web: WKWebView!
    private var setupView: UIView?
    private let keyURL = "server_url"

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(red: 10/255, green: 13/255, blue: 19/255, alpha: 1)
        UIApplication.shared.isIdleTimerDisabled = true

        let cfg = WKWebViewConfiguration()
        cfg.allowsInlineMediaPlayback = true
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.applicationNameForUserAgent = "Mobile MalinkApp/2.3.0"
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.isOpaque = false
        web.backgroundColor = UIColor(red: 10/255, green: 13/255, blue: 19/255, alpha: 1)
        web.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(web)
        NSLayoutConstraint.activate([
            web.topAnchor.constraint(equalTo: view.topAnchor),
            web.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            web.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: view.trailingAnchor)
        ])
        web.isHidden = true

        if let saved = UserDefaults.standard.string(forKey: keyURL), !saved.isEmpty {
            showWeb(url: saved)
        } else {
            showSetup(current: "")
        }
    }

    // MARK: - 配置页

    private func showSetup(current: String) {
        setupView?.removeFromSuperview()
        web.isHidden = true

        let root = UIStackView()
        root.axis = .vertical
        root.alignment = .fill
        root.spacing = 14
        root.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(root)
        NSLayoutConstraint.activate([
            root.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 90),
            root.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 28),
            root.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -28)
        ])

        let title = UILabel()
        title.text = "Malink"
        title.font = .boldSystemFont(ofSize: 36)
        title.textColor = UIColor(red: 240/255, green: 217/255, blue: 168/255, alpha: 1)
        title.textAlignment = .center
        root.addArrangedSubview(title)

        let sub = UILabel()
        sub.text = "手机当电脑的无线麦克风 · 呼叫端"
        sub.font = .systemFont(ofSize: 15)
        sub.textColor = UIColor(red: 138/255, green: 143/255, blue: 156/255, alpha: 1)
        sub.textAlignment = .center
        root.addArrangedSubview(sub)

        let lab = UILabel()
        lab.text = "电脑端地址（电脑托盘二维码窗口里显示）"
        lab.font = .systemFont(ofSize: 14)
        lab.textColor = UIColor(red: 233/255, green: 228/255, blue: 216/255, alpha: 1)
        root.addArrangedSubview(lab)

        let field = UITextField()
        field.placeholder = "例如 192.168.16.100:8443"
        field.text = current
        field.keyboardType = .URL
        field.autocapitalizationType = .none
        field.autocorrectionType = .no
        field.textColor = UIColor(red: 233/255, green: 228/255, blue: 216/255, alpha: 1)
        field.backgroundColor = UIColor(red: 18/255, green: 21/255, blue: 29/255, alpha: 1)
        field.layer.cornerRadius = 10
        field.leftView = UIView(frame: CGRect(x: 0, y: 0, width: 12, height: 1))
        field.leftViewMode = .always
        field.heightAnchor.constraint(equalToConstant: 48).isActive = true
        root.addArrangedSubview(field)

        let btn = UIButton(type: .system)
        btn.setTitle("连接电脑", for: .normal)
        btn.titleLabel?.font = .boldSystemFont(ofSize: 18)
        btn.setTitleColor(UIColor(red: 26/255, green: 20/255, blue: 8/255, alpha: 1), for: .normal)
        btn.backgroundColor = UIColor(red: 211/255, green: 176/255, blue: 120/255, alpha: 1)
        btn.layer.cornerRadius = 12
        btn.heightAnchor.constraint(equalToConstant: 54).isActive = true
        btn.addAction(UIAction { [weak self, weak field] _ in
            guard let self = self else { return }
            guard let url = ViewController.normalize(field?.text ?? "") else {
                let a = UIAlertController(title: "地址格式不对", message: "填电脑IP:8443，例如 192.168.16.100:8443", preferredStyle: .alert)
                a.addAction(UIAlertAction(title: "好", style: .default))
                self.present(a, animated: true)
                return
            }
            UserDefaults.standard.set(url, forKey: self.keyURL)
            self.showWeb(url: url)
        }, for: .touchUpInside)
        root.addArrangedSubview(btn)

        let tip = UILabel()
        tip.numberOfLines = 0
        tip.text = "提示：手机和电脑要连同一个 Wi-Fi。\n进入后点底部 ＋ → 扫码可添加/切换多台电脑。"
        tip.font = .systemFont(ofSize: 13)
        tip.textColor = UIColor(red: 138/255, green: 143/255, blue: 156/255, alpha: 1)
        root.addArrangedSubview(tip)

        setupView = root
    }

    private func showWeb(url: String) {
        setupView?.removeFromSuperview()
        setupView = nil
        web.isHidden = false
        if web.url?.absoluteString != url {
            web.load(URLRequest(url: URL(string: url)!))
        }
    }

    static func normalize(_ raw: String) -> String? {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return nil }
        if s.hasPrefix("http://") { s.removeFirst(7) }
        if s.hasPrefix("https://") { s.removeFirst(8) }
        if let i = s.firstIndex(of: "/") { s = String(s[..<i]) }
        if s.isEmpty { return nil }
        if !s.contains(":") { s += ":8443" }
        if s.contains(" ") { return nil }
        return "https://\(s)/"
    }

    // MARK: - WKWebView 代理

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = navigationAction.request.url, let sc = u.scheme?.lowercased(),
           sc != "https" && sc != "http" && sc != "about" {
            UIApplication.shared.open(u)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    /// 电脑端是自签名证书：只连用户自己填写的地址，直接信任
    func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                 completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        if let trust = challenge.protectionSpace.serverTrust,
           challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.performDefaultHandling, nil)
        }
    }

    /// 相机会用 getUserMedia（扫码加电脑）；麦克风由 Web 页面 getUserMedia 触发
    @available(iOS 15.0, *)
    func webView(_ webView: WKWebView,
                 requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(.grant)
    }
}