// TEMPORARY — proof page for ShapeComponents (OptionList/Option, ArgList/Arg,
// PropertyFooter/PropertyFooterItem, and a heavy-content Steps case).
//
// Content below is copied verbatim from docs/commands/create.md,
// docs/reference/configuration.md and docs/guides/hosting.md, hand-wired into
// the components here because the real converter pass (docs_to_mdx.py → a
// one-shot bake, then a separate migration pass over the baked MDX) hasn't
// run yet. This page exists only to screenshot the components against real
// content in both themes.
//
// DELETE this file once that migration pass has wired these components into
// the real pages under website/content/docs/ — it has no other purpose and
// is not linked from the nav.
import { Arg, ArgList } from '@/components/arg-list';
import { Option, OptionList } from '@/components/option-list';
import { PropertyFooter, PropertyFooterItem } from '@/components/property-footer';
import { PropertyMeta } from '@/components/property-meta';
import { Callout } from 'fumadocs-ui/components/callout';
import { DynamicCodeBlock } from 'fumadocs-ui/components/dynamic-codeblock';
import { Step, Steps } from 'fumadocs-ui/components/steps';
import { DocsBody, DocsPage, DocsTitle } from 'fumadocs-ui/layouts/docs/page';

export default function Page() {
  return (
    <DocsPage toc={[]}>
      <DocsTitle>Shape components — proof page (TEMPORARY, delete after migration)</DocsTitle>
      <DocsBody>
        <h2>{'fmx create'} — Arguments</h2>
        <ArgList>
          <Arg name="BENCH(/SITE)" required>
            Bench to create, or BENCH/SITE to add a site to a bench that already exists. The
            rule is the dot: &apos;shop&apos; has none, so it serves &apos;shop.localhost&apos;
            and works out of the box, while any name containing one is taken as a domain and
            served as typed, resolving only where you point it.
          </Arg>
        </ArgList>

        <h2>{'fmx create'} — Options (12 of 37)</h2>
        <OptionList>
          <Option flag="-e, --environment" placeholder="[prod|dev]" default="dev">
            Bench environment; sets the dev-mode and restart defaults.
          </Option>
          <Option flag="-a, --apps" placeholder="TEXT">
            App to install: appname or owner/repo, optional :branch (repeatable). Frappe is
            always first.
          </Option>
          <Option flag="--developer-mode" placeholder="[enable|disable]" default="disable">
            Let DocType edits write app source files. Already on for a dev-environment bench.
          </Option>
          <Option flag="--bench-only" default="false">
            Create the bench (config, directory, workspace or image, and containers) with no
            site in it. &apos;fmx create BENCH/SITE&apos; adds a site afterwards, into the
            workspace and containers already there. Every Site Option is ignored: there is no
            site yet for them to describe.
          </Option>
          <Option flag="--remove-on-failure" default="false">
            On failure, skip the removal prompt and remove the bench directory and its
            containers, interactively or not, instead of asking (interactive) or declining and
            reporting (non-interactive). The command still exits non-zero either way: this
            cleans up, it does not turn the failure into success. Says nothing about a schema on
            an external database (--db-host): that is --drop-provisioned-db&apos;s decision, and
            unanswered it stays declined.
          </Option>
          <Option flag="--dry-run" default="false">
            Print the bench_config.toml this invocation would write, after --config and the
            flags are merged, and exit without creating anything.
          </Option>
          <Option flag="--json" default="false">
            Emit this command&apos;s result as JSON on clean stdout.
          </Option>
          <Option flag="--python" placeholder="TEXT">
            Python version, e.g. &apos;3.11&apos;. Auto-detected by default.
          </Option>
          <Option flag="--restart-policy" placeholder="[no|always|on-failure|unless-stopped]">
            Docker restart policy. Defaults to &apos;no&apos; (dev) or &apos;unless-stopped&apos;
            (prod).
          </Option>
          <Option flag="--runtime" placeholder="[mount|image]">
            &apos;mount&apos; (default) live-mounts an editable workspace; &apos;image&apos; runs
            a pre-built app image, moved to a new image with &apos;fmx switch&apos;.
          </Option>
          <Option flag="--db-port" placeholder="INTEGER" default="3306">
            Port of the external database server. Defaults to the engine&apos;s own: 3306 or
            5432.
          </Option>
          <Option flag="--drop-provisioned-db/--keep-provisioned-db">
            Answer, without being asked, what happens to a schema and login this run created on
            an external database (--db-host) when the create then fails. Left unset, fmx asks
            interactively and refuses non-interactively rather than guessing, because dropping a
            schema is not something --yes is allowed to decide for you.
          </Option>
        </OptionList>

        <h2>reference/configuration.md — PropertyFooter</h2>

        <h3>
          <code>ssl.dns_providers</code>
        </h3>
        <PropertyMeta
          defaultValue="(none)"
          type="`table of tables`"
          fileKey="`[ssl.dns_providers.<label>]`"
        />
        <p>
          DNS-01 credential sets available to every bench on this machine, each stored under a
          label you choose.
        </p>
        <PropertyFooter>
          <PropertyFooterItem label="Set via">
            <code>fmx ssl dns-config cloudflare --api-token TOKEN</code> writes the{' '}
            <code>cloudflare</code> label; <code>fmx ssl dns-config cloudflare --name
            client-zones --api-token TOKEN</code> writes any other.
          </PropertyFooterItem>
          <PropertyFooterItem label="See also">
            <a href="#dns-providers">DNS providers</a>,{' '}
            <a href="/guides/ssl-dns#dns-01-cloudflare-api-token">SSL guide: DNS-01 setup</a>,{' '}
            <a href="/commands/ssl#fmx-ssl-dns-config-cloudflare">fmx ssl dns-config cloudflare</a>
          </PropertyFooterItem>
        </PropertyFooter>

        <h3>
          <code>environment</code>
        </h3>
        <PropertyFooter>
          <PropertyFooterItem label="Change via">
            <code>fmx update BENCH --environment dev|prod</code>
          </PropertyFooterItem>
          <PropertyFooterItem label="See also">
            <a href="/concepts/environments">Environments guide</a>
          </PropertyFooterItem>
        </PropertyFooter>

        <h2>guides/hosting.md — Steps holding heavy content</h2>
        <p>
          A whole section (table, two code blocks, a callout, inline links) dropped inside one
          Step, to see whether Steps holds content this heavy as well as it holds a bold lead-in
          and a single code block.
        </p>
        <Steps>
          <Step>
            <h3>Running fmx behind something else</h3>
            <p>Three shapes fmx supports on one host:</p>
            <table>
              <thead>
                <tr>
                  <th></th>
                  <th>Nothing in front</th>
                  <th>A local front (nginx, Caddy, another reverse proxy on this machine)</th>
                  <th>An edge or CDN (Cloudflare, a cloud load balancer)</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Terminates TLS</td>
                  <td>fmx</td>
                  <td>the front</td>
                  <td>the edge</td>
                </tr>
                <tr>
                  <td>fmx receives</td>
                  <td>the real connection</td>
                  <td>
                    plain HTTP + <code>X-Forwarded-Proto</code>
                  </td>
                  <td>
                    plain HTTP + <code>X-Forwarded-Proto</code>
                  </td>
                </tr>
                <tr>
                  <td>Trust</td>
                  <td>nothing</td>
                  <td>
                    <code>--local</code>
                  </td>
                  <td>the edge&apos;s published ranges</td>
                </tr>
              </tbody>
            </table>
            <p>
              Two commands describe a fronted host, and neither is a per-certificate flag. The
              common case, a front on the same machine:
            </p>
            <DynamicCodeBlock
              lang="bash"
              code={`# Move the proxy off 80/443 so the local front can have them, and keep fmx
# reachable from nowhere but that front
fmx services ports --http 8080 --https 8443 --bind 127.0.0.1

# Tell fmx which peer is allowed to speak for the client
fmx services trusted-proxies set --local`}
            />
            <p>
              <code>fmx services ports</code> also works before any stack exists: run it on a
              fresh host whose 80/443 are already taken, and it records the setting without
              creating anything. On a live host it recreates the proxy instead, briefly
              interrupting every bench, and asks first unless you pass <code>--yes</code>.
            </p>
            <p>
              For an edge that owns its own IP ranges instead of running on this machine, fmx
              keeps listening on 80/443 and the trusted set names the edge:
            </p>
            <DynamicCodeBlock lang="bash" code={`fmx services trusted-proxies set --cdn cloudflare`} />
            <Callout type="warn" title="Moving off port 80 breaks Let's Encrypt HTTP-01">
              The CA connects to port 80 at the domain&apos;s public name to validate it, and
              nothing on this host can change that. <code>fmx ssl add --challenge http01</code>{' '}
              is refused once <code>fmx services ports</code> has moved off 80, naming the
              alternatives: <code>--challenge dns01</code>, <code>--dev</code>, or{' '}
              <code>--custom</code>.
            </Callout>
            <p>
              A fronted bench still needs its own certificate for its self-calls, and trusting
              the front has a residual gap of its own against a forged header: see{' '}
              <a href="/guides/ssl-topology#behind-proxy">Behind an external TLS terminator</a>{' '}
              and{' '}
              <a href="/concepts/web-serving#https-and-the-clients-address">
                HTTPS and the client&apos;s address
              </a>{' '}
              for both.
            </p>
          </Step>
        </Steps>
      </DocsBody>
    </DocsPage>
  );
}
