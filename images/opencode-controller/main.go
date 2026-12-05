// opencode-controller runs OpenCode sessions on Agent Substrate, one actor for each session. It logs
// users in with OIDC, keeps sessions as Session objects, creates, resumes and suspends their actors,
// proxies the OpenCode UI of each actor to its owner, and gives each actor its egress policy.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/coreos/go-oidc/v3/oidc"
	"golang.org/x/oauth2"
	"k8s.io/apimachinery/pkg/runtime"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/cache"
	"sigs.k8s.io/controller-runtime/pkg/manager"
	metricsserver "sigs.k8s.io/controller-runtime/pkg/metrics/server"
)

func main() {
	if err := run(); err != nil {
		slog.Error("opencode-controller", "err", err)
		os.Exit(1)
	}
}

func run() error {
	configFile := flag.String("config", "/etc/opencode-controller/config.json", "the config file that the chart renders")
	secretDir := flag.String("secrets", "/var/run/secrets/opencode-controller", "holds oidc-client-secret, cookie-key and opencode-password")
	ateDir := flag.String("ate", "/var/run/ate", "holds token, the ServiceAccount token for ate-api-server, and api-ca.pem")
	routerDir := flag.String("router", "/var/run/router-client", "holds credential-bundle.pem, the pod certificate, and router-ca.pem")
	routerAddr := flag.String("router-addr", "atenet-router.ate-system.svc:443", "the address of atenet-router")
	listen := flag.String("listen", ":8080", "the address of the web server")
	flag.Parse()

	cfg, err := loadConfig(*configFile)
	if err != nil {
		return err
	}
	secret := func(name string) (string, error) {
		b, err := os.ReadFile(*secretDir + "/" + name)
		return strings.TrimSpace(string(b)), err
	}
	cookieKey, err := secret("cookie-key")
	if err != nil {
		return err
	}
	if len(cookieKey) < 32 {
		return errors.New("cookie-key must have at least 32 characters")
	}
	clientSecret, err := secret("oidc-client-secret")
	if err != nil {
		return err
	}

	scheme := runtime.NewScheme()
	if err := clientgoscheme.AddToScheme(scheme); err != nil {
		return err
	}
	if err := addToScheme(scheme); err != nil {
		return err
	}
	mgr, err := ctrl.NewManager(ctrl.GetConfigOrDie(), manager.Options{
		Scheme:  scheme,
		Metrics: metricsserver.Options{BindAddress: "0"},
		Cache:   cache.Options{DefaultNamespaces: map[string]cache.Config{cfg.Namespace: {}}},
	})
	if err != nil {
		return err
	}

	ate, err := dialAte(cfg.Substrate.Namespace, *ateDir+"/token", *ateDir+"/api-ca.pem")
	if err != nil {
		return err
	}
	routerHost, _, err := net.SplitHostPort(*routerAddr)
	if err != nil {
		return fmt.Errorf("router-addr: %w", err)
	}
	transport := newRouterTransport(routerHost, *routerDir+"/credential-bundle.pem", *routerDir+"/router-ca.pem")
	rc := &routerClient{
		base:     &url.URL{Scheme: "https", Host: *routerAddr},
		atespace: cfg.Substrate.Atespace,
		password: func() (string, error) { return secret("opencode-password") },
		http:     &http.Client{Transport: transport, Timeout: callTimeout},
	}

	ctx := ctrl.SetupSignalHandler()
	provider, err := oidc.NewProvider(ctx, cfg.OIDC.Issuer)
	if err != nil {
		return fmt.Errorf("OIDC discovery: %w", err)
	}
	w := newWeb(cfg, mgr.GetClient(), rc, []byte(cookieKey))
	w.verifier = provider.Verifier(&oidc.Config{ClientID: cfg.OIDC.ClientID})
	w.oauth = &oauth2.Config{
		ClientID: cfg.OIDC.ClientID, ClientSecret: clientSecret, Endpoint: provider.Endpoint(),
		RedirectURL: "https://" + cfg.Host + "/callback", Scopes: cfg.OIDC.Scopes,
	}

	c := &controller{cfg: cfg, kube: mgr.GetClient(), ate: ate, oc: rc, now: time.Now}
	if err := mgr.Add(manager.RunnableFunc(c.run)); err != nil {
		return err
	}
	server := &http.Server{Addr: *listen, Handler: w, ReadHeaderTimeout: 10 * time.Second}
	if err := mgr.Add(manager.RunnableFunc(func(ctx context.Context) error {
		go func() {
			<-ctx.Done()
			shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			_ = server.Shutdown(shutdown)
		}()
		if err := server.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
			return err
		}
		return nil
	})); err != nil {
		return err
	}
	slog.Info("starting", "host", cfg.Host, "atespace", cfg.Substrate.Atespace, "template", cfg.Substrate.Template)
	return mgr.Start(ctx)
}
