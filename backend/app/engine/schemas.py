"""Engine schemas, moved from CodeSense (repository map, snippet, error)."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class LanguageSummary(BaseModel):
    name: str = Field(min_length=1)
    file_count: int = Field(ge=1)


class RepositoryMapSummary(BaseModel):
    total_files: int = Field(ge=0)
    total_folders: int = Field(ge=0)
    languages: list[LanguageSummary]


class RepositoryMapFile(BaseModel):
    path: str = Field(min_length=1)
    type: Literal["file"] = "file"
    language: str = Field(min_length=1)


class RepositoryMapDirectory(BaseModel):
    path: str = Field(min_length=1)
    type: Literal["directory"] = "directory"
    children: list["RepositoryMapNode"]


RepositoryMapNode = RepositoryMapFile | RepositoryMapDirectory
RepositoryMapDirectory.model_rebuild()

FlowNodeKind = Literal[
    "frontend",
    "backend",
    "service",
    "schema",
    "test",
    "config",
    "external",
    "other",
]
FlowEdgeKind = Literal["import", "api", "schema", "tests", "deploy", "external"]


class FlowNode(BaseModel):
    """One file (or aggregated/external) node in the flowchart map."""

    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    path: str = ""
    group: str = Field(min_length=1)
    language: str = "Unknown"
    kind: FlowNodeKind = "other"
    description: str = ""


class FlowEdge(BaseModel):
    """A dependency: source uses/calls target."""

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    label: str = ""
    kind: FlowEdgeKind = "import"


class FlowGroup(BaseModel):
    """A folder group box in the flowchart map."""

    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    kind: FlowNodeKind = "other"


class RepositoryMapResponse(BaseModel):
    repository_id: str = Field(min_length=1)
    # Exact commit the held snapshot describes; null when unresolved
    # (snapshot age unknown). Additive: older clients ignore it.
    imported_commit_sha: str | None = None
    summary: RepositoryMapSummary
    structure: list[RepositoryMapNode]
    # Flowchart dependency map. Optional so older clients keep working.
    nodes: list[FlowNode] = Field(default_factory=list)
    edges: list[FlowEdge] = Field(default_factory=list)
    groups: list[FlowGroup] = Field(default_factory=list)


class CodeSnippet(BaseModel):
    path: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    content: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_line_range(self) -> "CodeSnippet":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be at least start_line")
        return self


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
