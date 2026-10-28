// Generated from contracts/openapi.yaml; SHA256 4aac5025467af8b10dddd61938e82ee1aea0a17d84411517c928539e09342500
export interface paths {
    "/healthz": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Check process liveness */
        get: operations["getHealth"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List owned documents */
        get: operations["listDocuments"];
        put?: never;
        /**
         * Upload a PDF and durably queue visual indexing
         * @description Streams at most 52428800 bytes; validates PDF magic and MIME. Returns only
         *     after storage succeeds and document/job enqueue commits. Rendered page limit
         *     is 100; encrypted, corrupt or oversized-page PDFs fail processing visibly.
         *     Same idempotency key and payload replays the original response; different
         *     payload or an in-flight request returns 409. Scope keys to owner + operation.
         *     After resource deletion the retained key replays a safe 404 instead of deleted data.
         */
        post: operations["uploadDocument"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        /** Get owned document status */
        get: operations["getDocument"];
        put?: never;
        post?: never;
        /**
         * Tombstone and durably queue private asset cleanup
         * @description Idempotent. Returns 202 for an existing own tombstone, 404 after hard deletion.
         *     Denies new reads/retrieval immediately; prior signed URLs may work until expiry.
         */
        delete: operations["deleteDocument"];
        options?: never;
        head?: never;
        /** Rename an owned document */
        patch: operations["renameDocument"];
        trace?: never;
    };
    "/v1/documents/{document_id}/retry": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Queue a failed document for another bounded attempt
         * @description Concurrent retries return the current active job; other invalid states return 409.
         */
        post: operations["retryDocument"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}/jobs/latest": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        /** Poll latest owned document job */
        get: operations["getLatestDocumentJob"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}/pages": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        /** List all rendered pages of a ready document in source order */
        get: operations["listDocumentPages"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}/content": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        /**
         * Authorize and sign original PDF for viewer
         * @description Client refreshes expired URL through this route; response is Cache-Control no-store.
         */
        get: operations["getDocumentContent"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}/pages/{page_id}/image": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
                page_id: components["parameters"]["PageId"];
            };
            cookie?: never;
        };
        /** Authorize page membership and sign full source image */
        get: operations["getPageImage"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/conversations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List owned conversations */
        get: operations["listConversations"];
        put?: never;
        /** Create a conversation scoped to ready owned documents */
        post: operations["createConversation"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/conversations/{conversation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        /** Get owned conversation metadata */
        get: operations["getConversation"];
        put?: never;
        post?: never;
        /** Delete owned conversation and messages */
        delete: operations["deleteConversation"];
        options?: never;
        head?: never;
        /** Rename owned conversation */
        patch: operations["renameConversation"];
        trace?: never;
    };
    "/v1/conversations/{conversation_id}/messages": {
        parameters: {
            query?: never;
            header?: never;
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        /** Read persisted messages and validated source citations */
        get: operations["listMessages"];
        put?: never;
        /**
         * Retrieve actual pages and persist an image-grounded answer
         * @description Synchronous non-streaming request on API container with 90-second provider
         *     deadline. Persist user/pending assistant first. One active turn per conversation;
         *     concurrent or in-flight same-key requests return 409. Same completed key and
         *     payload replays existing result. Persist failures and expose via message list.
         *     Deleted/not-ready scoped documents yield 409; no automatic scope narrowing.
         *     Deleted conversations replay a safe 404; deleted source scope replays 409.
         *     Retain keys and request hashes while clearing deleted private cached content.
         */
        post: operations["askQuestion"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        Error: {
            error: {
                code: string;
                message: string;
                /** Format: uuid */
                request_id: string;
                /** @default false */
                retryable: boolean;
            };
        };
        TitleInput: {
            title: string;
        };
        Document: {
            /** Format: uuid */
            id: string;
            title: string;
            filename: string;
            /** @enum {string} */
            status: "upload_pending" | "queued" | "processing" | "ready" | "failed" | "deleting";
            page_count: number | null;
            /** Format: date-time */
            created_at: string;
            /** Format: date-time */
            updated_at: string;
            error_code: string | null;
        };
        Job: {
            /** Format: uuid */
            id: string;
            /** Format: uuid */
            document_id: string;
            /** @enum {string} */
            kind: "ingest" | "delete";
            /** @enum {string} */
            status: "queued" | "rendering" | "embedding" | "indexing" | "completed" | "failed";
            attempt: number;
            /** Format: date-time */
            created_at: string;
            /** Format: date-time */
            updated_at: string;
            error_code: string | null;
        };
        Page: {
            /**
             * Format: uuid
             * @description Stable for original document lifetime across index rebuilds
             */
            id: string;
            /** Format: uuid */
            document_id: string;
            page_number: number;
            /** @description Full rendered page width in pixels */
            width: number;
            /** @description Full rendered page height in pixels */
            height: number;
        };
        Conversation: {
            /** Format: uuid */
            id: string;
            title: string;
            /** @description Can be empty after source deletion; no new questions then */
            document_ids: string[];
            /** @description False if any original scoped document was deleted or is not ready; never silently narrow scope */
            scope_available: boolean;
            /** Format: date-time */
            created_at: string;
            /** Format: date-time */
            updated_at: string;
        };
        Message: {
            /** Format: uuid */
            id: string;
            /** Format: uuid */
            conversation_id: string;
            /** @enum {string} */
            role: "user" | "assistant";
            /** @enum {string} */
            status: "pending" | "completed" | "failed";
            content: string | null;
            /** @enum {string|null} */
            answer_status: "grounded" | "insufficient_evidence" | null;
            citations: components["schemas"]["Citation"][];
            /** Format: date-time */
            created_at: string;
            error_code: string | null;
        };
        Citation: {
            /** Format: uuid */
            id: string;
            /** Format: uuid */
            document_id: string;
            /** Format: uuid */
            page_id: string;
            page_number: number;
            rank: number;
            /** Format: uuid */
            index_version: string;
            /** @description Optional full-page normalized x0,y0,x1,y1; ordered positive-area box */
            bbox?: number[];
        };
    };
    responses: {
        /**
         * @description JSON error (including FastAPI validation errors): 400 invalid_request, 401
         *     unauthenticated, 404 not_found, 409 conflict/not_ready/scope_unavailable, 413 upload_too_large,
         *     415 unsupported_media_type, 422 validation_error, 429 rate_limited,
         *     502 ai_unavailable, 504 ai_timeout, 500 internal_error. Retry-After on 429/503.
         *     Safe messages only; never paths, signed URLs, provider payloads or secrets.
         */
        Error: {
            headers: {
                [name: string]: unknown;
            };
            content: {
                "application/json": components["schemas"]["Error"];
            };
        };
        /** @description Document and job committed; processing happens asynchronously */
        DocumentAccepted: {
            headers: {
                [name: string]: unknown;
            };
            content: {
                "application/json": {
                    document: components["schemas"]["Document"];
                    job: components["schemas"]["Job"];
                };
            };
        };
        /** @description Authorized asset; Cache-Control no-store; expires within 300 seconds */
        SignedAsset: {
            headers: {
                "Cache-Control"?: "no-store";
                [name: string]: unknown;
            };
            content: {
                "application/json": {
                    /** Format: uri */
                    url: string;
                    /** Format: date-time */
                    expires_at: string;
                    /** @enum {string} */
                    content_type: "application/pdf" | "image/png" | "image/jpeg";
                };
            };
        };
    };
    parameters: {
        DocumentId: string;
        ConversationId: string;
        PageId: string;
        /** @description Opaque stable pagination cursor, scoped to owner and query */
        Cursor: string;
        Limit: number;
        /** @description Owner and operation scoped UUID; store request hash and result IDs for 24h minimum */
        IdempotencyKey: string;
    };
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    getHealth: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Process is alive (does not assert GPU or provider readiness) */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        /** @constant */
                        status: "ok";
                    };
                };
            };
        };
    };
    listDocuments: {
        parameters: {
            query?: {
                /** @description Opaque stable pagination cursor, scoped to owner and query */
                cursor?: components["parameters"]["Cursor"];
                limit?: components["parameters"]["Limit"];
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Owned documents ordered by created_at and id descending */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        items: components["schemas"]["Document"][];
                        next_cursor: string | null;
                    };
                };
            };
            default: components["responses"]["Error"];
        };
    };
    uploadDocument: {
        parameters: {
            query?: never;
            header: {
                /** @description Owner and operation scoped UUID; store request hash and result IDs for 24h minimum */
                "Idempotency-Key": components["parameters"]["IdempotencyKey"];
            };
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "multipart/form-data": {
                    /**
                     * Format: binary
                     * @description PDF only, including scanned PDFs
                     */
                    file: string;
                    title?: string;
                };
            };
        };
        responses: {
            202: components["responses"]["DocumentAccepted"];
            413: components["responses"]["Error"];
            415: components["responses"]["Error"];
            default: components["responses"]["Error"];
        };
    };
    getDocument: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Current document state */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Document"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    deleteDocument: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Document is deleting; poll document until 404 */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Document"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    renameDocument: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["TitleInput"];
            };
        };
        responses: {
            /** @description Updated document */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Document"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    retryDocument: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            202: components["responses"]["DocumentAccepted"];
            default: components["responses"]["Error"];
        };
    };
    getLatestDocumentJob: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Current stage; no arbitrary progress percentage */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Job"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    listDocumentPages: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description At most 100 pages, ordered by page_number */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        items: components["schemas"]["Page"][];
                    };
                };
            };
            default: components["responses"]["Error"];
        };
    };
    getDocumentContent: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: components["responses"]["SignedAsset"];
            default: components["responses"]["Error"];
        };
    };
    getPageImage: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: components["parameters"]["DocumentId"];
                page_id: components["parameters"]["PageId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: components["responses"]["SignedAsset"];
            default: components["responses"]["Error"];
        };
    };
    listConversations: {
        parameters: {
            query?: {
                /** @description Opaque stable pagination cursor, scoped to owner and query */
                cursor?: components["parameters"]["Cursor"];
                limit?: components["parameters"]["Limit"];
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Conversations ordered by created_at and id descending */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        items: components["schemas"]["Conversation"][];
                        next_cursor: string | null;
                    };
                };
            };
            default: components["responses"]["Error"];
        };
    };
    createConversation: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": {
                    /** @default New conversation */
                    title?: string;
                    document_ids: string[];
                };
            };
        };
        responses: {
            /** @description Conversation created; scope cannot be changed */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Conversation"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    getConversation: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Conversation and fixed document scope */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Conversation"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    deleteConversation: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Conversation deleted */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            default: components["responses"]["Error"];
        };
    };
    renameConversation: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["TitleInput"];
            };
        };
        responses: {
            /** @description Updated conversation */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Conversation"];
                };
            };
            default: components["responses"]["Error"];
        };
    };
    listMessages: {
        parameters: {
            query?: {
                /** @description Opaque stable pagination cursor, scoped to owner and query */
                cursor?: components["parameters"]["Cursor"];
                limit?: components["parameters"]["Limit"];
            };
            header?: never;
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Messages ordered by created_at and id ascending */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        items: components["schemas"]["Message"][];
                        next_cursor: string | null;
                    };
                };
            };
            default: components["responses"]["Error"];
        };
    };
    askQuestion: {
        parameters: {
            query?: never;
            header: {
                /** @description Owner and operation scoped UUID; store request hash and result IDs for 24h minimum */
                "Idempotency-Key": components["parameters"]["IdempotencyKey"];
            };
            path: {
                conversation_id: components["parameters"]["ConversationId"];
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": {
                    content: string;
                    /** @default 5 */
                    top_k?: number;
                };
            };
        };
        responses: {
            /** @description User turn and completed assistant answer */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        user_message: components["schemas"]["Message"];
                        assistant_message: components["schemas"]["Message"];
                    };
                };
            };
            default: components["responses"]["Error"];
        };
    };
}
