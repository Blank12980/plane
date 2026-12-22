/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo } from "react";
import { observer } from "mobx-react";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import Link from "next/link";
import useSWR from "swr";
import DOMPurify from "dompurify";
import { Button } from "@plane/propel/button";
import { PlaneLockup } from "@plane/propel/icons";
import { getFileURL } from "@plane/utils";
import { LogoSpinner } from "@/components/common/logo-spinner";
import { buildCanonicalWorkspacePath, findWorkspaceBySlugOrAlias } from "@/helpers/workspace-redirect";
import { useWorkspace } from "@/hooks/store/use-workspace";
import { useUser } from "@/hooks/store/user";
import { useAppRouter } from "@/hooks/use-app-router";
import { clientAccessService } from "@/services/client-access.service";
import { WorkspaceService } from "@/services/workspace.service";
import { sanitizeClientHtml } from "@/helpers/client-content";

const workspaceService = new WorkspaceService();

function ClientPage() {
  const { workspaceSlug } = useParams();
  const slug = workspaceSlug.toString();
  const pathname = usePathname();
  const router = useAppRouter();
  const searchParams = useSearchParams();
  const { workspaces, fetchWorkspaces, getWorkspaceBySlug } = useWorkspace();
  const { signOut } = useUser();

  const matchedWorkspace = useMemo(() => findWorkspaceBySlugOrAlias(workspaces, slug), [workspaces, slug]);
  const isKnownAlias = Boolean(matchedWorkspace?.isAlias);
  const shouldResolveSlug = Boolean(workspaces && Object.keys(workspaces).length > 0 && !matchedWorkspace && slug);

  const { data: resolvedSlug, isLoading: isResolvingSlug } = useSWR(
    shouldResolveSlug ? ["CLIENT_WORKSPACE_SLUG_RESOLVE", slug] : null,
    () => workspaceService.resolveWorkspaceSlug(slug),
    { revalidateIfStale: false, revalidateOnFocus: false, shouldRetryOnError: false }
  );

  useEffect(() => {
    if (!matchedWorkspace?.isAlias) return;
    const search = typeof window !== "undefined" ? window.location.search : "";
    const hash = typeof window !== "undefined" ? window.location.hash : "";
    const target = buildCanonicalWorkspacePath(pathname, slug, matchedWorkspace.workspace.slug, search, hash);
    if (target) router.replace(target);
  }, [matchedWorkspace, pathname, slug, router]);

  useEffect(() => {
    if (!resolvedSlug?.is_alias || !resolvedSlug.canonical_slug) return;
    const search = typeof window !== "undefined" ? window.location.search : "";
    const hash = typeof window !== "undefined" ? window.location.hash : "";
    const target = buildCanonicalWorkspacePath(pathname, slug, resolvedSlug.canonical_slug, search, hash);
    if (target) {
      void fetchWorkspaces().catch((error: unknown) => {
        console.error("Failed to refresh workspaces during client alias redirect", error);
      });
      router.replace(target);
    }
  }, [resolvedSlug, pathname, slug, router, fetchWorkspaces]);

  const isRedirecting = isKnownAlias || (shouldResolveSlug && (isResolvingSlug || resolvedSlug?.is_alias));
  const {
    data: resources,
    error,
    mutate,
  } = useSWR(isRedirecting ? null : ["CLIENT_RESOURCES", slug], () => clientAccessService.resources(slug), {
    refreshInterval: 15000,
    shouldRetryOnError: false,
  });
  const selectedId = searchParams.get("resource") || resources?.[0]?.id;
  const { data: detail, error: detailError } = useSWR(
    !isRedirecting && selectedId ? ["CLIENT_RESOURCE", slug, selectedId] : null,
    () => clientAccessService.detail(slug, selectedId!),
    { refreshInterval: 15000, shouldRetryOnError: false }
  );

  if (isRedirecting) {
    return (
      <div className="grid min-h-screen place-items-center bg-surface-1">
        <LogoSpinner />
      </div>
    );
  }
  const renderHtml = (html: string) => (
    <div
      className="max-w-none break-words text-primary prose [&_img]:max-w-full"
      dangerouslySetInnerHTML={{
        __html: sanitizeClientHtml(
          html,
          DOMPurify.sanitize,
          (assetId) => getFileURL(`/api/workspaces/${slug}/client-resources/${selectedId}/files/${assetId}/`) || ""
        ),
      }}
    />
  );

  return (
    <div className="flex h-full min-h-screen flex-col bg-surface-1 text-primary">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-subtle px-6 py-4">
        <div className="flex items-center gap-5">
          <PlaneLockup className="h-10 w-auto text-primary" />
          <div>
            <h1 className="font-semibold">{getWorkspaceBySlug(slug)?.name}</h1>
            <p className="text-13 text-secondary">Доступные задачи и страницы · Только просмотр</p>
          </div>
        </div>
        <div className="flex items-center gap-4">
          <Link href="/invitations">Приглашения</Link>
          <Button
            variant="ghost"
            onClick={() => {
              void signOut().catch((signOutError: unknown) => console.error("Sign out failed", signOutError));
            }}
          >
            Выйти
          </Button>
        </div>
      </header>
      {error ? (
        <div className="p-8" role="alert">
          Не удалось загрузить доступные материалы.{" "}
          <Button variant="secondary" onClick={() => void mutate()}>
            Повторить
          </Button>
        </div>
      ) : !resources ? (
        <LogoSpinner />
      ) : resources.length === 0 ? (
        <div className="m-auto max-w-lg p-8 text-center">
          <h2 className="text-20 font-semibold">Пока нет доступных материалов</h2>
          <p className="mt-3 text-secondary">
            Администратор пространства может открыть вам отдельные задачи и страницы. Они появятся здесь.
          </p>
          <Button className="mt-5" variant="secondary" onClick={() => void mutate()}>
            Проверить доступ
          </Button>
        </div>
      ) : (
        <div className="grid min-h-0 flex-1 md:grid-cols-[20rem_1fr]">
          <nav
            aria-label="Доступные материалы"
            className="max-h-64 overflow-y-auto border-b border-subtle p-4 md:max-h-none md:border-r md:border-b-0"
          >
            {resources.map((resource) => (
              <Link
                key={resource.id}
                href={`/${slug}/client?resource=${resource.id}`}
                className={`mb-2 block rounded p-3 ${selectedId === resource.id ? "bg-layer-2" : "hover:bg-layer-1"}`}
              >
                <span className="text-11 text-secondary">
                  {resource.resource_type === "issue" ? "Задача" : "Страница"} · {resource.project_name}
                </span>
                <div className="mt-1 text-13">
                  {resource.identifier} {resource.name}
                </div>
              </Link>
            ))}
          </nav>
          <main className="min-w-0 overflow-y-auto p-6 md:p-10">
            {detailError ? (
              <p role="alert">Материал недоступен. Возможно, администратор закрыл доступ.</p>
            ) : !detail ? (
              <LogoSpinner />
            ) : (
              <article className="mx-auto max-w-4xl space-y-6">
                <h2 className="text-24 font-semibold">
                  {detail.identifier} {detail.name}
                </h2>
                {detail.status && (
                  <p className="text-13 text-secondary">
                    Статус: {detail.status}
                    {detail.target_date ? ` · Срок: ${detail.target_date}` : ""}
                  </p>
                )}
                {renderHtml(detail.description_html)}
                {detail.attachments.length > 0 && (
                  <section className="space-y-2">
                    <h3 className="font-medium">Файлы</h3>
                    {detail.attachments.map((asset) => (
                      <a
                        className="block text-accent-primary underline"
                        key={asset.id}
                        href={getFileURL(asset.url)}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {asset.name}
                      </a>
                    ))}
                  </section>
                )}
                {!!detail.comments?.length && (
                  <section className="space-y-4">
                    <h3 className="font-medium">Комментарии</h3>
                    {detail.comments.map((comment) => (
                      <div key={comment.id} className="rounded border border-subtle p-4">
                        <p className="mb-2 text-13 text-secondary">{comment.author}</p>
                        {renderHtml(comment.html)}
                      </div>
                    ))}
                  </section>
                )}
              </article>
            )}
          </main>
        </div>
      )}
    </div>
  );
}

export default observer(ClientPage);
