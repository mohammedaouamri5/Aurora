package main

import (
	"errors"
	"net/http"
	"strings"

	"gorm.io/gorm"
)

type authUser struct {
	ID          string `json:"id"`
	Name        string `json:"name"`
	Email       string `json:"email"`
	Voice       string `json:"voice"`
	Provider    string `json:"provider"`
	LLMProvider string `json:"llmProvider"`
	ChatModel   string `json:"chatModel"`
	TitleModel  string `json:"titleModel"`
}

func userToAuthUser(u *User) authUser {
	return authUser{
		ID:          u.UserID.String(),
		Name:        u.Name,
		Email:       u.Email,
		Voice:       u.Voice,
		Provider:    u.Provider,
		LLMProvider: u.LLMProvider,
		ChatModel:   u.ChatModel,
		TitleModel:  u.TitleModel,
	}
}

func isValidCredentials(name, email, password string) bool {
	return strings.TrimSpace(name) != "" &&
		strings.TrimSpace(email) != "" &&
		strings.TrimSpace(password) != ""
}

func (gw *Gateway) handleRegister(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Name     string `json:"name"`
		Email    string `json:"email"`
		Password string `json:"password"`
	}
	if err := decodeJSON(r, &body); err != nil || !isValidCredentials(body.Name, body.Email, body.Password) {
		writePlain(w, http.StatusBadRequest, `{"error":"name, email and password are required"}`)
		return
	}

	user := User{
		Name:     body.Name,
		Email:    body.Email,
		Password: []byte(hashPassword(body.Password)),
	}
	if err := gw.db.Create(&user).Error; err != nil {
		if errors.Is(err, gorm.ErrDuplicatedKey) {
			writePlain(w, http.StatusConflict, `{"error":"email already registered"}`)
			return
		}
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}

	writeJSON(w, http.StatusCreated, userToAuthUser(&user))
}

func (gw *Gateway) handleLogin(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Email    string `json:"email"`
		Password string `json:"password"`
	}
	if err := decodeJSON(r, &body); err != nil || body.Email == "" || body.Password == "" {
		writePlain(w, http.StatusBadRequest, `{"error":"email and password required"}`)
		return
	}

	user, err := gw.authenticate(body.Email, body.Password)
	if err != nil {
		writeErr(w, err)
		return
	}

	token, err := gw.issueAccessToken(user)
	if err != nil {
		writeErr(w, err)
		return
	}
	refreshToken, err := gw.issueRefreshToken(user)
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"token":        token,
		"refreshToken": refreshToken,
		"user":         userToAuthUser(user),
	})
}

// handleRegisterLogin preserves the legacy one-shot register-and-login flow.
func (gw *Gateway) handleRegisterLogin(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Name     string `json:"name"`
		Email    string `json:"email"`
		Password string `json:"password"`
	}
	if err := decodeJSON(r, &body); err != nil || !isValidCredentials(body.Name, body.Email, body.Password) {
		writePlain(w, http.StatusBadRequest, `{"error":"name, email and password are required"}`)
		return
	}

	user := User{
		Name:     body.Name,
		Email:    body.Email,
		Password: []byte(hashPassword(body.Password)),
	}
	if err := gw.db.Create(&user).Error; err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}

	token, err := gw.issueAccessToken(&user)
	if err != nil {
		writeErr(w, err)
		return
	}
	refreshToken, err := gw.issueRefreshToken(&user)
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{"token": token, "refreshToken": refreshToken})
}

// handleRefresh exchanges a valid refresh token for a fresh access token and
// a rotated refresh token. Both are issued to the user the refresh token
// belongs to, so a deleted user's tokens stop working immediately.
func (gw *Gateway) handleRefresh(w http.ResponseWriter, r *http.Request) {
	var body struct {
		RefreshToken string `json:"refreshToken"`
	}
	if err := decodeJSON(r, &body); err != nil || strings.TrimSpace(body.RefreshToken) == "" {
		writePlain(w, http.StatusBadRequest, `{"error":"refreshToken is required"}`)
		return
	}

	claims, err := gw.parseToken(body.RefreshToken)
	if err != nil || claims.Type != tokenTypeRefresh {
		writePlain(w, http.StatusUnauthorized, `{"error":"invalid refresh token"}`)
		return
	}

	var user User
	if err := gw.db.First(&user, "user_id = ?", claimsUserID(claims)).Error; err != nil {
		writePlain(w, http.StatusUnauthorized, `{"error":"user not found"}`)
		return
	}

	token, err := gw.issueAccessToken(&user)
	if err != nil {
		writeErr(w, err)
		return
	}
	refreshToken, err := gw.issueRefreshToken(&user)
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{"token": token, "refreshToken": refreshToken})
}

func (gw *Gateway) handleMe(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	var user User
	if err := gw.db.First(&user, "user_id = ?", userID).Error; err != nil {
		writePlain(w, http.StatusUnauthorized, `{"error":"user not found"}`)
		return
	}
	writeJSON(w, http.StatusOK, userToAuthUser(&user))
}

// handleUpdateMe lets a user change their own voice/provider preferences.
func (gw *Gateway) handleUpdateMe(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var body struct {
		Voice       *string `json:"voice"`
		Provider    *string `json:"provider"`
		Name        *string `json:"name"`
		LLMProvider *string `json:"llmProvider"`
		ChatModel   *string `json:"chatModel"`
		TitleModel  *string `json:"titleModel"`
	}
	if err := decodeJSON(r, &body); err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid body"}`)
		return
	}

	var user User
	if err := gw.db.First(&user, "user_id = ?", userID).Error; err != nil {
		writePlain(w, http.StatusNotFound, `{"error":"user not found"}`)
		return
	}
	if body.Voice != nil {
		user.Voice = strings.TrimSpace(*body.Voice)
	}
	if body.Provider != nil {
		user.Provider = strings.TrimSpace(*body.Provider)
	}
	if body.Name != nil {
		if name := strings.TrimSpace(*body.Name); name != "" {
			user.Name = name
		}
	}
	if body.LLMProvider != nil {
		if p := strings.TrimSpace(*body.LLMProvider); p != "" {
			user.LLMProvider = p
		}
	}
	if body.ChatModel != nil {
		if m := strings.TrimSpace(*body.ChatModel); m != "" {
			user.ChatModel = m
		}
	}
	if body.TitleModel != nil {
		if m := strings.TrimSpace(*body.TitleModel); m != "" {
			user.TitleModel = m
		}
	}
	if err := gw.db.Save(&user).Error; err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, userToAuthUser(&user))
}

// handleListUsers lists every registered user (admin/dev helper). It returns
// only the app-facing fields; credentials are never exposed.
func (gw *Gateway) handleListUsers(w http.ResponseWriter, r *http.Request) {
	var users []User
	if err := gw.db.Order("created_at ASC").Find(&users).Error; err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	out := make([]authUser, 0, len(users))
	for i := range users {
		out = append(out, userToAuthUser(&users[i]))
	}
	writeJSON(w, http.StatusOK, map[string]any{"users": out})
}

func (gw *Gateway) handleLogout(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{"message": "success"})
}
