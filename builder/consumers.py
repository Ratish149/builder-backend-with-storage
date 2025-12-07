import json

from asgiref.sync import sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from .file_service import FileService


class LiveEditConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.workspace_id = self.scope["url_route"]["kwargs"]["workspace_id"]
        self.room_group_name = f"workspace_{self.workspace_id}"

        # Join room group
        await self.channel_layer.group_add(self.room_group_name, self.channel_name)

        await self.accept()

        # Initialize FileService and send initial tree
        # Using sync_to_async because FileService uses blocking I/O (local storage)
        self.file_service = await sync_to_async(FileService)(self.workspace_id)

        # Send initial tree
        tree = await sync_to_async(self.file_service.generate_tree)()
        await self.send(text_data=json.dumps(tree))

    async def disconnect(self, close_code):
        # Leave room group
        await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
            action = data.get("action")
            print(f"[{self.room_group_name}] Received action: {action}")

            if action == "open_file":
                path = data.get("path")
                print(f"Opening file: {path}")
                content = await sync_to_async(self.file_service.read_file)(path)
                await self.send(
                    text_data=json.dumps(
                        {"action": "file_content", "path": path, "content": content}
                    )
                )

            elif action == "update_file":
                path = data.get("path")
                print(f"Updating file: {path}")
                content = data.get("content")
                await sync_to_async(self.file_service.write_file)(path, content)

                # Notify OTHER clients in the group
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        "type": "file_updated_event",
                        "path": path,
                        "sender_channel_name": self.channel_name,
                    },
                )

                # Send confirmation to self (optional, but good for UI state)
                await self.send(
                    text_data=json.dumps({"action": "file_updated", "path": path})
                )

            elif action == "get_tree":
                print("Generating tree...")
                tree = await sync_to_async(self.file_service.generate_tree)()
                await self.send(text_data=json.dumps(tree))

            elif action == "github_clone":
                repo_url = data.get("repo_url")
                token = data.get("token")
                print(f"Cloning repo: {repo_url}")
                await sync_to_async(self.file_service.clone_repo)(repo_url, token)

                # Send updated tree
                tree = await sync_to_async(self.file_service.generate_tree)()
                await self.send(text_data=json.dumps(tree))

            elif action == "github_push":
                message = data.get("message")
                token = data.get("token")
                print("Pushing changes to GitHub...")
                await sync_to_async(self.file_service.push_changes)(message, token)
                print("Push successful. Workspace deleted.")

                # Notify clients workspace is deleted
                await self.channel_layer.group_send(
                    self.room_group_name, {"type": "workspace_deleted_event"}
                )

                # Send confirmation to self
                await self.send(text_data=json.dumps({"action": "workspace_deleted"}))

        except Exception as e:
            print(f"Error in consumer: {e}")
            # Send error back to client
            await self.send(text_data=json.dumps({"error": str(e)}))

    # Handler for group messages
    async def file_updated_event(self, event):
        # Exclude the sender
        if self.channel_name != event.get("sender_channel_name"):
            await self.send(
                text_data=json.dumps({"action": "file_updated", "path": event["path"]})
            )

    async def workspace_deleted_event(self, event):
        await self.send(text_data=json.dumps({"action": "workspace_deleted"}))
