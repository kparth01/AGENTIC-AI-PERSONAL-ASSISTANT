import TextFieldComp from "./commons/TextFieldComp";
import ButtonComp from '../components/commons/ButtonComp';
import Box from '@mui/material/Box';
import api from '../api';
import { useEffect, useRef, useState } from "react";
import { Message, ChatResponse, ChatMsgHistory } from "../types/models";
import Avatar from '@mui/material/Avatar';
import Typography from "@mui/material/Typography";

const Chat = ({ setTopics, selectedItem, chatHistory: history, setChatHistory: setHistory, mobile = false }: any) => {
    const bubbleMax = mobile ? '85%' : '70%';
    const [formData, setFormData] = useState({
        message: '',
    });
    const [pending, setPending] = useState(false);
    const bottomRef = useRef<HTMLDivElement | null>(null);

    useEffect(() => {
        bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    }, [history, pending]);
    // const [history, setHistory] = useState<Message[]>([]);

    useEffect(() => {

        if (selectedItem) {
            const userMsg: Message = {
                role: 'user',
                content: '',
                timestamp: Date.now(),
                sessionId: selectedItem
            }

            api.post(`/chat-history-messages`, userMsg)
                .then((res) => {
                    console.log("res.data: ", res.data)
                    const data: ChatMsgHistory = res.data;
                    data?.messages.map((element: any, idx: number) => {
                        const assistantMsg: Message = {
                            role: element.role,
                            content: element.content,
                            timestamp: Date.now(),
                        };
                        setHistory((prev: any) => [...prev, assistantMsg]);
                    })
                })
            .finally(() => {
                console.log("Request completed")
            });
        }
    }, [selectedItem])

    const cleanUpOnDelete = () => {
        setHistory([]);
        api.delete('/context');
    }
    
    const onChange = (e: any) => {
        setFormData({
            message: e.target.value
        });
    }

    const handleSubmit = async (event: any) => {
        event.preventDefault();
        if (!formData.message.trim() || pending) return;

        const userMsg: Message = {
            role: 'user',
            content: formData.message,
            timestamp: Date.now(),
            sessionId: selectedItem
        }
        
        setHistory((prev: any) => [...prev, userMsg])
        setFormData({
            message: ''
        });

        setPending(true);
        const res = await api.post(`/chat`, userMsg)
        .then((res) => {
            console.log("res.data: ", res.data)
            const data: ChatResponse = res.data;
            
            const assistantMsg: Message = {
                role: 'assistant',
                content: data.reply,
                timestamp: Date.now(),
                images: data.images,
            };

            setTopics((prev: any[]) =>
                prev.map((t) =>
                    t.sessionId === selectedItem ? { ...t, topic: data.topic } : t
                )
            );            
            setHistory((prev: any) => [...prev, assistantMsg]);

        })
        .catch((error) => {
            const detail = error?.response?.status === 401 ? 'Access key missing or wrong. Reload the page to enter it.'
                : 'Could not reach the assistant. Please try again.';
            setHistory((prev: any) => [...prev, { role: 'assistant', content: detail, timestamp: Date.now() }]);
        })
        .finally(() => {
            setPending(false);
        })
    }

    return(
        <>
            {/* <Container fixed> */}
            <Box sx={{ display: 'flex', 
                flexDirection: 'column', 
                height: mobile ? '100%' : '80%', 
                minHeight: 0,
                overflow: 'hidden' }}
            >
                <Box 
                    sx={{ bgcolor: '#fafafb', 
                        // height: '100vh', 
                        flexGrow: 1,
                        display: 'flex', 
                        flexDirection: 'column', 
                        gap: 1, 
                        overflowY: 'auto', p: mobile ? 1.5 : 2,
                        overscrollBehavior: 'contain' }}
                    >
                    {history.map((chat: any, idx: number) => {
                        const isUser = chat.role === 'user';
                        return (
                            <>
                                <Box key={idx} 
                                    sx={{ display: 'flex', 
                                            justifyContent: isUser ? 'flex-end' : 'flex-start' 
                                        }}
                                    >
                                    {isUser ? 
                                        <>
                                            <Box component="section" 
                                                sx={{ p: '8px 16px',
                                                    borderRadius: '16px',          
                                                    bgcolor: '#1976D2',
                                                    color: '#ffffff',
                                                    display: 'inline-flex',        
                                                    alignItems: 'center',
                                                    gap: 1,
                                                    maxWidth: bubbleMax,               
                                                    wordBreak: 'break-word',
                                                }}
                                            >
                                                <Typography sx={{ textAlign: 'right' }}>{chat.content}</Typography>
                                            </Box> 
                                            &nbsp;&nbsp; <Avatar key={idx} alt="You" src="/static/images/avatar/2.jpg" /> 
                                        </>
                                        :
                                        <>
                                            <Avatar key={idx} alt="Assistant" src="/static/images/avatar/2.jpg" /> &nbsp;&nbsp;
                                            <Box component="section" 
                                                sx={{ p: '8px 16px',
                                                    borderRadius: '16px',          
                                                    bgcolor: '#bed5ec',
                                                    color: '#010101',
                                                    display: 'inline-flex',        
                                                    alignItems: 'center',
                                                    gap: 1,
                                                    maxWidth: bubbleMax,               
                                                    wordBreak: 'break-word',
                                                }}
                                            >
                                                <Box>
                                                    <Typography sx={{ textAlign: 'left', whiteSpace: 'pre-wrap' }}>{chat.content}</Typography>
                                                    {chat.images?.map((src: string, i: number) => (
                                                        <Box key={i} component="img" src={src} alt="Screenshot"
                                                            sx={{ display: 'block', maxWidth: '100%', mt: 1, borderRadius: 1 }} />
                                                    ))}
                                                </Box>
                                            </Box>
                                        </>
                                    }
                                </Box>
                            </>
                        )
                    })}
                    {pending && <Typography sx={{ color: 'text.secondary', fontStyle: 'italic', pl: 7 }}>Jarvis is working...</Typography>}
                    <div ref={bottomRef} />
                </Box>
                <Box
                    component="form"
                    onSubmit={handleSubmit}
                    sx={mobile ? {
                        display: 'flex', alignItems: 'center', gap: 1,
                        px: 1.5, pt: 1,
                        pb: 'calc(8px + env(safe-area-inset-bottom))',
                        borderTop: '1px solid #e0e0e0', bgcolor: 'background.paper',
                        // 16px stops iOS Safari zooming in on focus
                        '& input': { fontSize: '16px' },
                        '& button': { minHeight: 48, minWidth: 72 },
                    } : { display: 'flex', 
                        alignItems: 'center', '& > :not(style)': { m: 1 } }}
                    noValidate
                    autoComplete="off"
                    >
                        <TextFieldComp 
                            label="Message"
                            id="chatId"
                            value={formData.message}
                            onChange={onChange}/>
                        <ButtonComp text="Send" />
                </Box>
            </Box>
            {/* </Container> */}
        </>
    )
}


export default Chat;