import type { components } from './api.generated';

export type AuthUserDTO = components['schemas']['AuthUserDTO'];
export type UserRole = AuthUserDTO['role'];
export type AuthTokenResponse = components['schemas']['AuthTokenResponse'];
export type RegisterPayload = components['schemas']['RegisterRequest'];
export type LoginPayload = components['schemas']['LoginRequest'];
export type LogoutResponse = components['schemas']['LogoutResponse'];
