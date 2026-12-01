package main

import (
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/google/uuid"
	"golang.org/x/crypto/bcrypt"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// User is the only table the gateway owns locally (auth); every other domain
// moved to its service.
type User struct {
	UserID      uuid.UUID `gorm:"type:uuid;default:uuid_generate_v4();primary_key"`
	Name        string    `gorm:"type:varchar(255);not null"`
	Email       string    `gorm:"uniqueIndex;not null"`
	Password    []byte    `gorm:"not null"`
	Voice       string    `gorm:"type:varchar(100);not null;default:af_sarah"`
	Provider    string    `gorm:"type:varchar(100);not null;default:''"`
	LLMProvider string    `gorm:"type:varchar(100);not null;default:ollama"`
	ChatModel   string    `gorm:"type:varchar(200);not null;default:qwen3:0.6b"`
	TitleModel  string    `gorm:"type:varchar(200);not null;default:qwen3:0.6b"`
}

// UserClaims mirrors the frontend contract: the decoded token's `User` object
// carries UserID/Name/Email (see authSlice login/signup).
type UserClaims struct {
	UserID      string `json:"UserID"`
	Name        string `json:"Name"`
	Email       string `json:"Email"`
	Voice       string `json:"Voice"`
	Provider    string `json:"Provider"`
	LLMProvider string `json:"LLMProvider"`
	ChatModel   string `json:"ChatModel"`
	TitleModel  string `json:"TitleModel"`
}

// Token types carried in the jwt `type` claim. Access tokens guard every
// protected route; refresh tokens can only be exchanged for a fresh access
// token at POST /api/auth/refresh.
const (
	tokenTypeAccess  = "access"
	tokenTypeRefresh = "refresh"
)

type Claims struct {
	User UserClaims `json:"User"`
	Type string     `json:"type,omitempty"`
	jwt.RegisteredClaims
}

// issueToken builds an HS256 token whose claims keep the legacy shape
// (`User` object + exp/iss) so already-issued sessions stay valid.
func (gw *Gateway) issueToken(user *User, expireHours int, tokenType string) (string, error) {
	now := time.Now()
	claims := &Claims{
		User: UserClaims{
			UserID:      user.UserID.String(),
			Name:        user.Name,
			Email:       user.Email,
			Voice:       user.Voice,
			Provider:    user.Provider,
			LLMProvider: user.LLMProvider,
			ChatModel:   user.ChatModel,
			TitleModel:  user.TitleModel,
		},
		Type: tokenType,
		RegisteredClaims: jwt.RegisteredClaims{
			Subject:   user.UserID.String(),
			Issuer:    user.UserID.String(),
			IssuedAt:  jwt.NewNumericDate(now),
			ExpiresAt: jwt.NewNumericDate(now.Add(time.Duration(expireHours) * time.Hour)),
		},
	}
	return jwt.NewWithClaims(jwt.SigningMethodHS256, claims).SignedString([]byte(gw.cfg.JWTSecret))
}

// issueAccessToken mints the short-lived token used on every API call.
func (gw *Gateway) issueAccessToken(user *User) (string, error) {
	return gw.issueToken(user, gw.cfg.JWTExpireHours, tokenTypeAccess)
}

// issueRefreshToken mints the long-lived token used to obtain new access
// tokens (and a rotated refresh token) at POST /api/auth/refresh.
func (gw *Gateway) issueRefreshToken(user *User) (string, error) {
	return gw.issueToken(user, gw.cfg.JWTRefreshExpireHours, tokenTypeRefresh)
}

func (gw *Gateway) parseToken(tokenStr string) (*Claims, error) {
	tok, err := jwt.ParseWithClaims(tokenStr, &Claims{}, func(t *jwt.Token) (any, error) {
		return []byte(gw.cfg.JWTSecret), nil
	}, jwt.WithValidMethods([]string{jwt.SigningMethodHS256.Alg()}))
	if err != nil {
		return nil, status.Error(codes.Unauthenticated, "invalid token")
	}
	claims, ok := tok.Claims.(*Claims)
	if !ok || !tok.Valid {
		return nil, status.Error(codes.Unauthenticated, "invalid token")
	}
	return claims, nil
}

// claimsUserID extracts the user id, preferring the modern Subject claim but
// falling back to the legacy Issuer / User.UserID claims so old tokens keep
// working after the migration.
func claimsUserID(c *Claims) string {
	if c.User.UserID != "" {
		return c.User.UserID
	}
	if c.Subject != "" {
		return c.Subject
	}
	return c.Issuer
}

// authenticate is the login credential check against the local users table.
func (gw *Gateway) authenticate(email, password string) (*User, error) {
	var user User
	if err := gw.db.First(&user, "email = ?", email).Error; err != nil {
		return nil, status.Error(codes.Unauthenticated, "invalid credentials")
	}
	if err := bcrypt.CompareHashAndPassword(user.Password, []byte(password)); err != nil {
		return nil, status.Error(codes.Unauthenticated, "invalid credentials")
	}
	return &user, nil
}

func hashPassword(pw string) string {
	b, err := bcrypt.GenerateFromPassword([]byte(pw), 14)
	if err != nil {
		return ""
	}
	return string(b)
}
