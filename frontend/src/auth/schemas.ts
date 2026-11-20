import { z } from 'zod';

// Messages are i18n keys; forms translate them with t().
const email = z.string().trim().min(1, 'validation.required').email('validation.email').max(254);
const password = z.string().min(8, 'validation.passwordMin').max(128, 'validation.passwordMax');
const code = z
  .string()
  .trim()
  .regex(/^\d{6}$/, 'validation.code');

export const loginSchema = z.object({
  email,
  password: z.string().min(1, 'validation.required'),
});

export const registerSchema = z
  .object({
    name: z.string().trim().min(2, 'validation.nameMin').max(80),
    email,
    password,
    confirmPassword: z.string(),
  })
  .refine((v) => v.password === v.confirmPassword, {
    path: ['confirmPassword'],
    message: 'validation.passwordsMatch',
  });

export const verifySchema = z.object({ code });
export const forgotSchema = z.object({ email });

export const resetSchema = z
  .object({
    email,
    code,
    newPassword: password,
    confirmPassword: z.string(),
  })
  .refine((v) => v.newPassword === v.confirmPassword, {
    path: ['confirmPassword'],
    message: 'validation.passwordsMatch',
  });

export type LoginForm = z.infer<typeof loginSchema>;
export type RegisterForm = z.infer<typeof registerSchema>;
export type VerifyForm = z.infer<typeof verifySchema>;
export type ForgotForm = z.infer<typeof forgotSchema>;
export type ResetForm = z.infer<typeof resetSchema>;
