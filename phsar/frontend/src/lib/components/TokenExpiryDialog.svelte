<script lang="ts">
    import * as Dialog from '#lib/components/ui/dialog/index.ts';
    import { Button } from '#lib/components/ui/button/index.ts';

    // Mounted when the session ends, not kept mounted with an `open` prop: dialogs share one
    // z-index and stack in mount order, so it would open behind any dialog mounted after it.
    let { onLogin }: { onLogin: () => void } = $props();

    let contentRef = $state<HTMLElement | null>(null);
</script>

<Dialog.Root open>
    <!-- Focus goes to the panel, not bits-ui's default first tabbable: this can open while the
         user is typing, and their next Space or Enter would press "Log in" unread. -->
    <Dialog.Content
        bind:ref={contentRef}
        onOpenAutoFocus={(e) => {
            e.preventDefault();
            contentRef?.focus({ preventScroll: true });
        }}
        class="sm:max-w-md"
        showCloseButton={false}
        onInteractOutside={(e) => e.preventDefault()}
        onEscapeKeydown={(e) => e.preventDefault()}
    >
        <Dialog.Header>
            <Dialog.Title>Session Expired</Dialog.Title>
            <Dialog.Description>
                Your session has expired. Please log in again to continue.
            </Dialog.Description>
        </Dialog.Header>
        <Dialog.Footer>
            <Button onclick={onLogin} class="w-full">Log in</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
