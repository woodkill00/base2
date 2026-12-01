"""The closed, bounded v1 draft catalog shared by draft and release staging."""
from __future__ import annotations

import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Copy = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Revision = Annotated[int, Field(strict=True, ge=0, le=2147483646)]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Hero(ClosedModel):
    id: UUID
    kind: Literal['hero']
    title: Title
    text: Copy = ''
    assetId: UUID | None = None
    imageAlt: Title | None = None

    @model_validator(mode='after')
    def check_media(self):
        if (self.assetId is None) != (self.imageAlt is None):
            raise ValueError('composer_media_requires_asset_and_alt')
        return self


class ServiceItem(ClosedModel):
    title: Title
    text: Copy


class Services(ClosedModel):
    id: UUID
    kind: Literal['services']
    title: Title
    items: Annotated[list[ServiceItem], Field(min_length=1, max_length=8)]


class FAQItem(ClosedModel):
    question: Title
    answer: Copy


class FAQ(ClosedModel):
    id: UUID
    kind: Literal['faq']
    title: Title
    items: Annotated[list[FAQItem], Field(min_length=1, max_length=8)]


class Contact(ClosedModel):
    id: UUID
    kind: Literal['contact']
    title: Title
    text: Copy


Block = Annotated[Hero | Services | FAQ | Contact, Field(discriminator='kind')]


class ComposerLayout(ClosedModel):
    schemaVersion: Literal[1]
    blocks: Annotated[list[Block], Field(max_length=16)]

    @model_validator(mode='after')
    def check_layout(self):
        ids = [block.id for block in self.blocks]
        if len(set(ids)) != len(ids):
            raise ValueError('composer_duplicate_block_id')
        for kind in ('hero', 'contact'):
            if sum(block.kind == kind for block in self.blocks) > 1:
                raise ValueError('composer_singleton_section')
        # Stay below the DB ceiling including jsonb-rendered structural whitespace.
        encoded = json.dumps(self.model_dump(mode='json'), ensure_ascii=False)
        if len(encoded.encode('utf8')) > 30000:
            raise ValueError('composer_layout_too_large')
        return self

    def media_ids(self) -> set[UUID]:
        return {item.assetId for item in self.blocks if isinstance(item, Hero) and item.assetId}


class ComposerDraftInput(ClosedModel):
    expectedRevision: Revision
    layout: ComposerLayout


class StagedComposerRevision(ClosedModel):
    """Immutable input for a release builder, not a public pointer or approval."""
    pageId: UUID
    revision: Revision
    layout: ComposerLayout
