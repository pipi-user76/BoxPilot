export interface UserRecord {
  id: string;
  username: string;
  is_admin: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface LoginRequest {
  username: string;
  password: string;
}

export interface RegisterRequest {
  username: string;
  password: string;
}

export interface NewUserRequest extends RegisterRequest {
  is_admin: boolean;
}

export interface PasswordResetRequest {
  password: string;
}

export interface AuthResponse {
  user: UserRecord;
  expires_at: string;
}

export interface BootstrapResponse {
  needs_admin: boolean;
}
