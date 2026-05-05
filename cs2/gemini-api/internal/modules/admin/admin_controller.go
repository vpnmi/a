// Package admin - Account Pool 管理 API
package admin

import (
	"gemini-web-to-api/internal/modules/providers"

	"github.com/gofiber/fiber/v3"
	"go.uber.org/zap"
)

type Controller struct {
	pool *providers.AccountPool
	log  *zap.Logger
}

func NewController(pool *providers.AccountPool, log *zap.Logger) *Controller {
	return &Controller{pool: pool, log: log}
}

// AddRequest payload (Cookie string 或 直接 PSID/PSIDTS 二选一)
type AddRequest struct {
	ID       string `json:"id,omitempty"` // 可选: 外部指定 ID (token_manager 传 Token.id)
	Name     string `json:"name"`
	Cookie   string `json:"cookie,omitempty"`
	Psid     string `json:"psid,omitempty"`
	Psidts   string `json:"psidts,omitempty"`
	ProxyURL string `json:"proxy_url,omitempty"`
}

type UpdateRequest struct {
	Name     *string `json:"name,omitempty"`
	Cookie   string  `json:"cookie,omitempty"` // 若提供则重新提取 psid/psidts
	Psid     *string `json:"psid,omitempty"`
	Psidts   *string `json:"psidts,omitempty"`
	ProxyURL *string `json:"proxy_url,omitempty"`
	Status   *string `json:"status,omitempty"`
}

// accountToDTO 避免内部字段 (mutex/client) 暴露
func accountToDTO(a *providers.Account) map[string]interface{} {
	return map[string]interface{}{
		"id":             a.ID,
		"name":           a.Name,
		"psid_preview":   maskCookie(a.Psid),
		"psidts_preview": maskCookie(a.Psidts),
		"proxy_url":      a.ProxyURL,
		"status":         a.Status,
		"fail_count":     a.FailCount,
		"use_count":      a.UseCount,
		"last_used_at":   a.LastUsedAt,
		"last_error":     a.LastError,
		"cooldown_until": a.CooldownUntil,
		"created_at":     a.CreatedAt,
		"updated_at":     a.UpdatedAt,
	}
}

func maskCookie(s string) string {
	if len(s) <= 12 {
		return s
	}
	return s[:8] + "..." + s[len(s)-4:]
}

// HandleList GET /admin/accounts
func (c *Controller) HandleList(ctx fiber.Ctx) error {
	items := c.pool.List()
	dtos := make([]map[string]interface{}, 0, len(items))
	for _, a := range items {
		dtos = append(dtos, accountToDTO(a))
	}
	return ctx.JSON(fiber.Map{"success": true, "count": len(dtos), "data": dtos})
}

// HandleGet GET /admin/accounts/:id
func (c *Controller) HandleGet(ctx fiber.Ctx) error {
	id := ctx.Params("id")
	a := c.pool.Get(id)
	if a == nil {
		return ctx.Status(fiber.StatusNotFound).JSON(fiber.Map{"error": "not found"})
	}
	return ctx.JSON(fiber.Map{"success": true, "data": accountToDTO(a)})
}

// HandleAdd POST /admin/accounts
func (c *Controller) HandleAdd(ctx fiber.Ctx) error {
	var req AddRequest
	if err := ctx.Bind().Body(&req); err != nil {
		return ctx.Status(fiber.StatusBadRequest).JSON(fiber.Map{"error": err.Error()})
	}
	psid, psidts := req.Psid, req.Psidts
	if req.Cookie != "" {
		// 从完整 cookie 字符串里提取
		psid = extractCookieValue(req.Cookie, "__Secure-1PSID")
		psidts = extractCookieValue(req.Cookie, "__Secure-1PSIDTS")
	}
	if psid == "" || psidts == "" {
		return ctx.Status(fiber.StatusBadRequest).JSON(fiber.Map{
			"error": "psid and psidts required (or provide a full cookie string)",
		})
	}
	acc := &providers.Account{
		ID:       req.ID, // 空字符串时 pool 自动生成 UUID
		Name:     req.Name,
		Psid:     psid,
		Psidts:   psidts,
		ProxyURL: req.ProxyURL,
	}
	added, err := c.pool.Add(acc)
	if err != nil {
		return ctx.Status(fiber.StatusConflict).JSON(fiber.Map{"error": err.Error()})
	}
	return ctx.Status(fiber.StatusCreated).JSON(fiber.Map{"success": true, "data": accountToDTO(added)})
}

// HandleUpdate PUT /admin/accounts/:id
func (c *Controller) HandleUpdate(ctx fiber.Ctx) error {
	id := ctx.Params("id")
	var req UpdateRequest
	if err := ctx.Bind().Body(&req); err != nil {
		return ctx.Status(fiber.StatusBadRequest).JSON(fiber.Map{"error": err.Error()})
	}

	updated, err := c.pool.Update(id, func(a *providers.Account) error {
		if req.Name != nil {
			a.Name = *req.Name
		}
		if req.Cookie != "" {
			// 用完整 cookie 字符串重抓
			psid := extractCookieValue(req.Cookie, "__Secure-1PSID")
			psidts := extractCookieValue(req.Cookie, "__Secure-1PSIDTS")
			if psid != "" {
				a.Psid = psid
			}
			if psidts != "" {
				a.Psidts = psidts
			}
		}
		if req.Psid != nil {
			a.Psid = *req.Psid
		}
		if req.Psidts != nil {
			a.Psidts = *req.Psidts
		}
		if req.ProxyURL != nil {
			a.ProxyURL = *req.ProxyURL
		}
		if req.Status != nil {
			a.Status = providers.AccountStatus(*req.Status)
		}
		return nil
	})
	if err != nil {
		return ctx.Status(fiber.StatusNotFound).JSON(fiber.Map{"error": err.Error()})
	}
	return ctx.JSON(fiber.Map{"success": true, "data": accountToDTO(updated)})
}

// HandleDelete DELETE /admin/accounts/:id
func (c *Controller) HandleDelete(ctx fiber.Ctx) error {
	id := ctx.Params("id")
	if err := c.pool.Remove(id); err != nil {
		return ctx.Status(fiber.StatusNotFound).JSON(fiber.Map{"error": err.Error()})
	}
	return ctx.JSON(fiber.Map{"success": true})
}

// HandleReset POST /admin/accounts/:id/reset (恢复 status=active)
func (c *Controller) HandleReset(ctx fiber.Ctx) error {
	id := ctx.Params("id")
	if err := c.pool.ResetStatus(id); err != nil {
		return ctx.Status(fiber.StatusNotFound).JSON(fiber.Map{"error": err.Error()})
	}
	return ctx.JSON(fiber.Map{"success": true})
}

// Register 注册到 router
func (c *Controller) Register(g fiber.Router) {
	g.Get("/accounts", c.HandleList)
	g.Post("/accounts", c.HandleAdd)
	g.Get("/accounts/:id", c.HandleGet)
	g.Put("/accounts/:id", c.HandleUpdate)
	g.Delete("/accounts/:id", c.HandleDelete)
	g.Post("/accounts/:id/reset", c.HandleReset)
}
