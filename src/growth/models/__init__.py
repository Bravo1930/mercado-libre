"""Modelos ORM de MELI GROWTH AI compatibles con PostgreSQL y SQLite."""

from src.growth.models.advertising_analytics import (
    GrowthAdsBudgetGuardrail,
    GrowthAdsCampaignAnalysis,
    GrowthAdsProductPerformance,
    GrowthAdsRecommendation,
)
from src.growth.models.ai_agent import (
    GrowthAiAgentConfig,
    GrowthAiAgentRecommendation,
    GrowthAiAgentReport,
    GrowthAiAgentRun,
    GrowthAiInferenceLog,
    GrowthAiKnowledgeChunk,
)
from src.growth.models.approval_center import (
    GrowthApprovalActionPolicy,
    GrowthApprovalDecision,
    GrowthApprovalExecutionLog,
    GrowthApprovalProposal,
)
from src.growth.models.competitive_intelligence import (
    GrowthComparableProduct,
    GrowthCompetitiveAnalysis,
    GrowthCompetitiveAnalysisRun,
)
from src.growth.models.listing_optimizer import (
    GrowthListingOptimization,
    GrowthListingOptimizationAuditLog,
)
from src.growth.models.pricing_engine import (
    GrowthPriceHistory,
    GrowthPricingProposal,
    GrowthPricingRule,
)
from src.growth.models.sales_opportunities import (
    GrowthSalesOpportunity,
    GrowthSalesOpportunityRun,
)
from src.growth.models.meli_integration import (
    GrowthMeliAccountAuth,
    GrowthMeliAdsSnapshot,
    GrowthMeliErrorLog,
    GrowthMeliInventorySnapshot,
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliPriceSnapshot,
    GrowthMeliPromotionSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
    GrowthMeliWebhookEvent,
)

__all__ = [
    "GrowthMeliAccountAuth",
    "GrowthMeliListing",
    "GrowthMeliPriceSnapshot",
    "GrowthMeliOrderSnapshot",
    "GrowthMeliInventorySnapshot",
    "GrowthMeliVisitMetric",
    "GrowthMeliPromotionSnapshot",
    "GrowthMeliAdsSnapshot",
    "GrowthMeliWebhookEvent",
    "GrowthMeliSyncCursor",
    "GrowthMeliErrorLog",
    "GrowthCompetitiveAnalysisRun",
    "GrowthCompetitiveAnalysis",
    "GrowthComparableProduct",
    "GrowthListingOptimization",
    "GrowthListingOptimizationAuditLog",
    "GrowthPricingRule",
    "GrowthPricingProposal",
    "GrowthPriceHistory",
    "GrowthSalesOpportunityRun",
    "GrowthSalesOpportunity",
    "GrowthAdsBudgetGuardrail",
    "GrowthAdsCampaignAnalysis",
    "GrowthAdsProductPerformance",
    "GrowthAdsRecommendation",
    "GrowthAiAgentConfig",
    "GrowthAiAgentRun",
    "GrowthAiAgentReport",
    "GrowthAiAgentRecommendation",
    "GrowthAiInferenceLog",
    "GrowthAiKnowledgeChunk",
    "GrowthApprovalProposal",
    "GrowthApprovalDecision",
    "GrowthApprovalExecutionLog",
    "GrowthApprovalActionPolicy",
]
