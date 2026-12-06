import type { z } from "zod";

import {
  AlertDetailSchema,
  AlertIOCSchema,
  AlertListResponseSchema,
  AlertSummarySchema,
  AssigneeListResponseSchema,
  AssigneeSchema,
  AuditEventSchema,
  AuditListResponseSchema,
  EnrichmentResultSchema,
} from "../schemas/alert";

/** Inferred types — single source of truth aligned with backend Pydantic schemas */
export type AlertSummary = z.infer<typeof AlertSummarySchema>;
export type AlertIOC = z.infer<typeof AlertIOCSchema>;
export type AlertDetail = z.infer<typeof AlertDetailSchema>;
export type EnrichmentResult = z.infer<typeof EnrichmentResultSchema>;
export type AlertListResponse = z.infer<typeof AlertListResponseSchema>;
export type Assignee = z.infer<typeof AssigneeSchema>;
export type AssigneeListResponse = z.infer<typeof AssigneeListResponseSchema>;
export type AuditEvent = z.infer<typeof AuditEventSchema>;
export type AuditListResponse = z.infer<typeof AuditListResponseSchema>;

export {
  AlertSummarySchema,
  AlertDetailSchema,
  AlertIOCSchema,
  AlertListResponseSchema,
  AssigneeSchema,
  AssigneeListResponseSchema,
  AuditEventSchema,
  AuditListResponseSchema,
  EnrichmentResultSchema,
  EnrichmentResultListSchema,
  WebSocketAlertPayloadSchema,
  WebSocketNewAlertFrameSchema,
} from "../schemas/alert";
