package app.casewatch;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.print.PrintAttributes;
import android.print.PrintManager;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * CaseWatch for Android: the hosted CaseWatch site in a WebView.
 * Same app, same rules: you still type every captcha; My cases stays on this phone (WebView storage).
 * Only the CaseWatch site opens inside the app; any other link opens in the phone's browser.
 */
public class MainActivity extends Activity {
    private static final Uri SITE = Uri.parse(BuildConfig.SITE_URL);

    private WebView web;   // the CaseWatch app
    private WebView doc;   // the official case page, shown on top so the search behind it is kept
    private View offline;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout root = new FrameLayout(this);
        web = new WebView(this);
        doc = new WebView(this);
        offline = offlineView();
        root.addView(web);
        root.addView(doc);
        root.addView(offline);
        doc.setVisibility(View.GONE);
        setContentView(root);
        setup(web);
        setup(doc);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (isOfficial(u)) {       // Official page / Download PDF: open on top, keep the app as it is
                    doc.loadUrl(u.toString());
                    doc.setVisibility(View.VISIBLE);
                    return true;
                }
                if (!isSite(u)) {          // eCourts links, anything else: the phone's browser
                    openOutside(u);
                    return true;
                }
                return false;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) offline.setVisibility(View.VISIBLE);
            }
        });

        doc.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                openOutside(req.getUrl()); // links on the portal's page need an eCourts session: browser
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                Uri u = Uri.parse(url);
                // "Download PDF" opens the official page with ?print=1. A WebView ignores the page's
                // print(), so hand the page to Android's print service, which offers Save as PDF.
                if (isOfficial(u) && "1".equals(u.getQueryParameter("print"))) printPage(view);
            }
        });

        if (state != null) web.restoreState(state);
        else web.loadUrl(SITE.toString());
    }

    private static void setup(WebView v) {
        WebSettings s = v.getSettings();
        s.setJavaScriptEnabled(true);      // the app is a single page
        s.setDomStorageEnabled(true);      // My cases lives in localStorage
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setSupportMultipleWindows(false); // target=_blank links come to shouldOverrideUrlLoading
    }

    private boolean isOfficial(Uri u) {
        return isSite(u) && u.getPath() != null && u.getPath().startsWith("/official/");
    }

    private boolean isSite(Uri u) {
        return "https".equals(u.getScheme()) && SITE.getHost().equalsIgnoreCase(u.getHost());
    }

    private void openOutside(Uri u) {
        if (!"https".equals(u.getScheme()) && !"http".equals(u.getScheme())) return; // no intent:, file:, etc.
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (ActivityNotFoundException ignored) {
        }
    }

    private void printPage(WebView view) {
        PrintManager pm = (PrintManager) getSystemService(PRINT_SERVICE);
        String name = "CaseWatch case " + (view.getTitle() == null ? "" : view.getTitle());
        pm.print(name, view.createPrintDocumentAdapter(name), new PrintAttributes.Builder()
                .setMediaSize(PrintAttributes.MediaSize.ISO_A4).build());
    }

    private View offlineView() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(64, 64, 64, 64);
        box.setBackgroundColor(getColor(R.color.paper));
        TextView t = new TextView(this);
        t.setText(R.string.offline);
        t.setTextColor(getColor(R.color.ink));
        t.setTextSize(16);
        t.setGravity(Gravity.CENTER);
        Button b = new Button(this);
        b.setText(R.string.retry);
        b.setOnClickListener(v -> {
            offline.setVisibility(View.GONE);
            web.reload();
        });
        box.addView(t);
        box.addView(b);
        box.setVisibility(View.GONE);
        box.setClickable(true);
        return box;
    }

    @Override
    public void onBackPressed() {
        if (doc.getVisibility() == View.VISIBLE) {
            doc.setVisibility(View.GONE);
            doc.loadUrl("about:blank");
        } else if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }
}
