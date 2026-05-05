package providers

import (
	"context"

	"gemini-web-to-api/internal/commons/configs"

	"github.com/gofiber/fiber/v3"
	"go.uber.org/fx"
	"go.uber.org/zap"
)

var Module = fx.Options(
	fx.Provide(NewProviderManager),
	fx.Provide(NewAccountPool),
	fx.Provide(NewImageProxy),
	fx.Invoke(RegisterProvider),
	fx.Invoke(BootstrapPool),
	fx.Invoke(RegisterImageProxyRoutes),
)

func RegisterImageProxyRoutes(app *fiber.App, ip *ImageProxy) {
	ip.RegisterRoutes(app)
}

func RegisterProvider(pm *ProviderManager, c *Client, log *zap.Logger) {
	pm.Register("gemini", c)

	// Initialize specifically this provider
	if err := c.Init(context.Background()); err != nil {
		log.Error("Gemini provider initialization failed (will retry in background)", zap.Error(err))
	}

	// Select Gemini as the active provider
	if err := pm.SelectProvider("gemini"); err != nil {
		log.Error("Failed to select Gemini provider", zap.Error(err))
	}
}

// BootstrapPool 启动时若 env 有 PSID/PSIDTS 且 pool 为空, 自动加入一个默认 account (向后兼容)
func BootstrapPool(pool *AccountPool, cfg *configs.Config, log *zap.Logger) {
	if len(pool.List()) > 0 {
		log.Info("account pool restored from disk", zap.Int("count", len(pool.List())))
		return
	}
	if cfg.Gemini.Secure1PSID != "" && cfg.Gemini.Secure1PSIDTS != "" {
		acc := &Account{
			Name:   "default-from-env",
			Psid:   cfg.Gemini.Secure1PSID,
			Psidts: cfg.Gemini.Secure1PSIDTS,
		}
		if added, err := pool.Add(acc); err != nil {
			log.Warn("bootstrap account failed", zap.Error(err))
		} else {
			log.Info("bootstrap account added from env", zap.String("id", added.ID))
		}
	} else {
		log.Info("account pool starting empty (no env PSID, use /admin/accounts to add)")
	}
}
