import type { components } from './api.generated';

export type ResearchBriefRequest = components['schemas']['ResearchBriefRequest'];
export type ResearchBriefResponse = components['schemas']['ResearchBriefResponse'];
export type ResearchClaimDTO = components['schemas']['ResearchClaimDTO'];
export type EvidenceSourceDTO = components['schemas']['EvidenceSourceDTO'];

export type ResearchLang = ResearchBriefResponse['lang'];
export type ResearchMode = ResearchBriefResponse['mode'];
export type ResearchReasonCode = NonNullable<ResearchBriefResponse['reason_code']>;
export type ClaimConfidence = ResearchClaimDTO['confidence'];
export type EvidenceSourceType = EvidenceSourceDTO['source_type'];
export type DisclaimerCode = ResearchBriefResponse['disclaimer_code'];
