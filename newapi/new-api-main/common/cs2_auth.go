package common

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"time"
)

var CS2AdminSecret string

func InitCS2AdminSecret() {
	CS2AdminSecret = os.Getenv("CS2_ADMIN_SECRET")
	if CS2AdminSecret == "" {
		CS2AdminSecret = "cs2_shared_key_change_me"
	}
}

type CS2CookiePayload struct {
	UID      int    `json:"uid"`
	Username string `json:"user"`
	Role     int    `json:"role"`
	Exp      int64  `json:"exp"`
}

func GenerateCS2Cookie(uid int, username string, role int) string {
	payload := CS2CookiePayload{
		UID:      uid,
		Username: username,
		Role:     role,
		Exp:      time.Now().Add(30 * 24 * time.Hour).Unix(),
	}
	data, _ := json.Marshal(payload)
	encoded := base64.RawURLEncoding.EncodeToString(data)
	mac := hmac.New(sha256.New, []byte(CS2AdminSecret))
	mac.Write([]byte(encoded))
	sig := hex.EncodeToString(mac.Sum(nil))
	return fmt.Sprintf("%s.%s", encoded, sig)
}

func ValidateCS2Cookie(cookie string) (*CS2CookiePayload, bool) {
	dot := -1
	for i := len(cookie) - 1; i >= 0; i-- {
		if cookie[i] == '.' {
			dot = i
			break
		}
	}
	if dot <= 0 || dot >= len(cookie)-1 {
		return nil, false
	}
	encoded := cookie[:dot]
	sig := cookie[dot+1:]

	mac := hmac.New(sha256.New, []byte(CS2AdminSecret))
	mac.Write([]byte(encoded))
	expected := hex.EncodeToString(mac.Sum(nil))
	if !hmac.Equal([]byte(sig), []byte(expected)) {
		return nil, false
	}

	data, err := base64.RawURLEncoding.DecodeString(encoded)
	if err != nil {
		return nil, false
	}
	var payload CS2CookiePayload
	if err := json.Unmarshal(data, &payload); err != nil {
		return nil, false
	}
	if time.Now().Unix() > payload.Exp {
		return nil, false
	}
	return &payload, true
}
